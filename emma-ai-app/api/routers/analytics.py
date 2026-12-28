"""/dashboard, /roi, /kpi, /insights - the read-only analytics surface.

These are aggregates over many tables; each returns the exact shape its screen
renders so a page paints from one round trip.

Read-only does not mean unguarded. Every route here is facility-wide management
data: ROI carries the home's financials (OWNER only, per the RBAC matrix), and
the dashboard and KPI aggregates are hidden from FRONTLINE entirely. Until 1.1
these took a bare `get_ctx`, so a staff token received 200 on all of them.
"""
from __future__ import annotations

from datetime import date as Date

from fastapi import APIRouter, Depends, Query

from api.deps import AuthCtx, require_read, require_write
from emma_core.models import RoiSettingsPatch
from emma_core.permissions import Feature
from emma_core.services import dashboard as dash
from emma_core.services import insights as insight_svc
from emma_core.services import kpi as kpi_svc
from emma_core.services import roi as roi_svc

router = APIRouter(tags=["analytics"])


# ── dashboard ────────────────────────────────────────────────────────────────
@router.get("/dashboard/summary")
def dashboard_summary(ctx: AuthCtx = Depends(require_read(Feature.DASHBOARD))):
    return {**dash.summary(ctx.client, ctx.facility_id),
            "highlights": insight_svc.facility_highlights(ctx.client, ctx.facility_id)}


# ── ROI ──────────────────────────────────────────────────────────────────────
# Matrix row "ROI / financials": F for OWNER, – for every other role. The
# baseline inputs were editable by anyone who could reach the page.
@router.get("/roi/settings")
def roi_settings(ctx: AuthCtx = Depends(require_read(Feature.ROI))):
    return roi_svc.get_settings(ctx.client, ctx.facility_id)


@router.put("/roi/settings")
def update_roi_settings(body: RoiSettingsPatch,
                        ctx: AuthCtx = Depends(require_write(Feature.ROI))):
    return roi_svc.update_settings(ctx.client, ctx.facility_id,
                                   body.model_dump(exclude_none=True), ctx.profile_id)


@router.get("/roi/summary")
def roi_summary(on: Date | None = Query(default=None, alias="date"),
                ctx: AuthCtx = Depends(require_read(Feature.ROI))):
    return roi_svc.summary(ctx.client, ctx.facility_id, on)


# ── KPI framework ────────────────────────────────────────────────────────────
# Guarded on Feature.KPI, not Feature.REPORTS. Cherry's RBAC v2 (1 Aug 2026)
# gives the KPI screens their own matrix row; it happens to match REPORTS today,
# and pointing at it directly means a future divergence is a one-line change
# here rather than a hunt for which endpoints were reports and which were KPIs.
@router.get("/kpi/overview")
def kpi_overview(period_id: str | None = Query(default=None),
                 ctx: AuthCtx = Depends(require_read(Feature.KPI))):
    return kpi_svc.overview(ctx.client, ctx.facility_id, period_id)


@router.get("/kpi/conflict-rate")
def conflict_rate(period_id: str | None = Query(default=None),
                  ctx: AuthCtx = Depends(require_read(Feature.KPI))):
    return kpi_svc.conflict_rate(ctx.client, ctx.facility_id, period_id)


@router.get("/kpi/an-gini")
def an_gini(period_id: str | None = Query(default=None),
            ctx: AuthCtx = Depends(require_read(Feature.KPI))):
    return kpi_svc.an_gini(ctx.client, ctx.facility_id, period_id)


@router.get("/kpi/shift-fairness")
def shift_fairness(period_id: str | None = Query(default=None),
                   ctx: AuthCtx = Depends(require_read(Feature.KPI))):
    return kpi_svc.shift_fairness(ctx.client, ctx.facility_id, period_id)


@router.get("/kpi/ai-acceptance")
def ai_acceptance(period_id: str | None = Query(default=None),
                  ctx: AuthCtx = Depends(require_read(Feature.KPI))):
    return kpi_svc.ai_acceptance(ctx.client, ctx.facility_id, period_id)


@router.get("/kpi/external-workforce")
def external_workforce(period_id: str | None = Query(default=None),
                       ctx: AuthCtx = Depends(require_read(Feature.KPI))):
    return kpi_svc.external_workforce(ctx.client, ctx.facility_id, period_id)


@router.get("/kpi/task-completion")
def task_completion(period_id: str | None = Query(default=None),
                    ctx: AuthCtx = Depends(require_read(Feature.KPI))):
    """The KPI strip's "Completion" card - % of assigned task codes ticked off."""
    return kpi_svc.task_completion(ctx.client, ctx.facility_id, period_id)


# Narrower than the other six, and narrower than compliance.
#
# The v1 guess put this under COMPLIANCE, reasoning that a therapist has a
# legitimate reason to see whether the floor is legally staffed. Cherry's RBAC v2
# overruled that: OWNER, NURSE_MGR, SCHEDULER and HR_AUDITOR only - ALLIED_HEALTH
# and ADMIN_CLERK are both out. Corrected 1 Aug 2026.
@router.get("/kpi/staffing-ratio-compliance")
def staffing_ratio_compliance(period_id: str | None = Query(default=None),
                              ctx: AuthCtx = Depends(
                                  require_read(Feature.KPI_STAFFING_RATIO))):
    return kpi_svc.staffing_ratio_compliance(ctx.client, ctx.facility_id, period_id)


# ── staff AI analysis ────────────────────────────────────────────────────────
@router.get("/staff/{staff_id}/ai-analysis")
def staff_ai_analysis(staff_id: str,
                      ctx: AuthCtx = Depends(require_read(Feature.STAFF_PORTFOLIO))):
    return insight_svc.staff_analysis(ctx.client, ctx.facility_id, staff_id)

# ── staffing tension / what-if / annual duty fairness ─────────────────────
from emma_core.services import tension as tension_svc
from pydantic import BaseModel as _BM
class WhatIfBody(_BM):
    headcount_change: int = 0
    agency_rate_per_shift: float = 0
    days: int = 42

@router.get("/analytics/tension-forecast")
def tension_forecast(days: int = Query(default=42, ge=1, le=366),
                     ctx: AuthCtx = Depends(require_read(Feature.DASHBOARD))):
    return tension_svc.forecast_for_facility(ctx.client, ctx.facility_id, days=days)

@router.post("/analytics/what-if")
def what_if(body: WhatIfBody, ctx: AuthCtx = Depends(require_read(Feature.DASHBOARD))):
    fc = tension_svc.forecast_for_facility(ctx.client, ctx.facility_id, days=body.days)
    return tension_svc.what_if(forecast=fc, headcount_change=body.headcount_change,
                               agency_rate_per_shift=body.agency_rate_per_shift)

@router.get("/analytics/annual-duty-fairness")
def annual_duty_fairness(max_spread: int = Query(default=5, ge=0),
                         ctx: AuthCtx = Depends(require_read(Feature.KPI))):
    return tension_svc.annual_fairness_for_facility(ctx.client, ctx.facility_id, max_spread=max_spread)

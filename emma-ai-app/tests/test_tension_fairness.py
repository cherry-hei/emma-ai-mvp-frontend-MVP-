from datetime import date
from emma_core.services.tension import tension_forecast, what_if, annual_duty_fairness, fiscal_year_bounds

def test_forecast_risk():
    f=tension_forecast(start=date(2027,1,1),days=3,leave=[{"date_start":"2027-01-02","date_end":"2027-01-02"}],
        incidents=[{"incident_date":"2027-01-02"}],holidays={date(2027,1,1)},
        coverage=[{"date":"2027-01-02","shift_type":"A","required":5,"present":3}],headcount=10)
    assert f["cells"][1]["coverage_gap"]==2 and f["cells"][1]["risk_score"]>f["cells"][0]["risk_score"]
    assert f["cells"][0]["is_public_holiday"]

def test_what_if():
    f=tension_forecast(start=date(2027,1,1),days=2,coverage=[{"date":"2027-01-01","shift_type":"A","required":5,"present":3}],headcount=10)
    w=what_if(forecast=f,headcount_change=2,agency_rate_per_shift=1000)
    assert w["total_gap_shifts"]==0 and w["estimated_agency_cost"]==0

def test_annual_fairness_flag_over_5():
    staff=[{"id":"a","rank":"RN"},{"id":"b","rank":"RN"}]
    cells=[{"staff_id":"a","shift_type":"AN"}]*10+[{"staff_id":"b","shift_type":"AN"}]*2
    r=annual_duty_fairness(cells,staff)
    assert not r["ok"] and r["violations"][0]["spread"]==8 and r["violations"][0]["average"]==6
    cells=[{"staff_id":"a","shift_type":"AN"}]*7+[{"staff_id":"b","shift_type":"AN"}]*2
    assert annual_duty_fairness(cells,staff)["ok"]

def test_fiscal_year_hk():
    assert fiscal_year_bounds(date(2026,12,28))==(date(2026,4,1),date(2027,3,31))
    assert fiscal_year_bounds(date(2027,2,1))==(date(2026,4,1),date(2027,3,31))
    assert fiscal_year_bounds(date(2027,4,1))==(date(2027,4,1),date(2028,3,31))
    staff=[{"id":"a","rank":"RN"},{"id":"b","rank":"RN"}]
    cells=[{"staff_id":"a","shift_type":"AN","date":"2026-03-31"}]*10+[{"staff_id":"b","shift_type":"AN","date":"2026-06-01"}]*2
    r=annual_duty_fairness(cells,staff,on=date(2026,12,28))
    assert r["fiscal_year_start"]=="2026-04-01" and r["ok"]  # prior FY excluded

'use client'
import { useEffect, useState } from 'react'
import { apiFetch } from '@/lib/api'
type Cell={date:string;risk_score:number;risk_level:string;leave_count:number;sick_count:number;coverage_gap:number;is_public_holiday:boolean}
export default function TensionPage(){
 const [cells,setCells]=useState<Cell[]>([]); const [change,setChange]=useState(0); const [whatif,setWhatif]=useState<any>(null); const [fair,setFair]=useState<any>(null)
 useEffect(()=>{apiFetch<any>('/analytics/tension-forecast?days=42').then(d=>setCells(d.cells)).catch(()=>{})
  apiFetch<any>('/analytics/annual-duty-fairness').then(setFair).catch(()=>{})},[])
 const run=()=>apiFetch<any>('/analytics/what-if',{method:'POST',body:JSON.stringify({headcount_change:change})}).then(setWhatif)
 const color=(c:Cell)=>c.risk_level==='high'?'#e11d48':c.risk_level==='medium'?'#f59e0b':'#22c55e'
 return <main style={{padding:24}}><h1>人手緊張預測</h1>
 <div style={{display:'grid',gridTemplateColumns:'repeat(7,1fr)',gap:6}}>{cells.map(c=>
  <div key={c.date} title={`${c.date} risk ${c.risk_score}`} style={{background:color(c),color:'#fff',padding:8,borderRadius:8}}>
   {c.date.slice(5)}{c.is_public_holiday?' PH':''}<br/>假期{c.leave_count} 病假{c.sick_count} 缺口{c.coverage_gap}</div>)}</div>
 <h2>What-if</h2><label>人手增減 <input type="number" value={change} onChange={e=>setChange(+e.target.value)}/></label>
 <button onClick={run}>計算</button>{whatif&&<p>總缺口 {whatif.total_gap_shifts} 更，估計 agency 成本 HK${whatif.estimated_agency_cost}</p>}
 <h2>年度 duty 公平（每款 duty 同職系相差 ≤5）</h2>
 {fair?.violations?.length?fair.violations.map((v:any,i:number)=><p key={i}>⚠ {v.duty} {v.rank} 平均{v.average} max{v.max} min{v.min} 相差{v.spread}</p>):<p>無超標</p>}
 </main>}

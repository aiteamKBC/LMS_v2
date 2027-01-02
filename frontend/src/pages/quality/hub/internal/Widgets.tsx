import type { ReactNode } from 'react';
import type { LucideIcon } from 'lucide-react';
import { CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import { num, pct, trend, type Row } from './data';
import s from './Internal.module.css';

export function Stat({ icon: Icon, name, value, caption, badge, children, tone='grey', tint=tone }:{
  icon:LucideIcon; name:string; value:string|number; caption:string; badge?:string;
  children:ReactNode; tone?:string; tint?:string;
}) {
  const label=typeof value==='number'?num(value):value;
  return <article className={s.stat} data-tone={tone}>
    <h2><span data-tint={tint}><Icon size={18}/></span>{name}</h2>
    <div className={s.figure}><strong>{label.endsWith('%')?<>{label.slice(0,-1)}<small> %</small></>:label}</strong>
      {badge && <span>{badge}</span>}</div>
    <p>{caption}</p><footer>{children}</footer>
  </article>;
}

export function Panel({ title, note, action, children }: {title:string; note?:ReactNode; action?:ReactNode; children:ReactNode}) {
  return <section className={s.panel}><div className={s.between}><div><h2>{title}</h2>{note&&<p>{note}</p>}</div>{action}</div>{children}</section>;
}

export function Bar({label,n,total,tone='red'}:{label:string;n:number;total:number;tone?:string}) {
  return <div className={s.bar} data-tone={tone}>
    <div>{label}</div><p><b>{pct(n,total)}</b> · {num(n)} of {num(total)}</p>
    <div aria-hidden="true"><span style={{width:total?Math.min(100,100*n/total)+'%':'0%'}}/></div>
  </div>;
}

export function Table({heads,rows}:{heads:string[];rows:(number|string)[][]}) {
  if(!rows.length)return <p>No dated records in this period.</p>;
  return <div className={s.scroll}><table><thead><tr>{heads.map((h,i)=><th key={i} scope="col">{h}</th>)}</tr></thead>
    <tbody>{rows.map(row=><tr key={row[0]}>{row.map((value,i)=><td key={i}>{typeof value==='number'?num(value):value}</td>)}</tr>)}</tbody>
  </table></div>;
}

export function Figures({items}:{items:[string,ReactNode][]}) {
  return <dl className={s.list}>{items.map(([label,value])=><div key={label}><dt>{label}</dt><dd>{typeof value==='number'?num(value):value}</dd></div>)}</dl>;
}

export function Chart({rows,weekly=false}:{rows:Row[];weekly?:boolean}) {
  const points=trend(rows,weekly);
  if(!points.length)return <p>No dated records to plot.</p>;
  const max=Math.max(...points.map(p=>p.value??0));
  const top=[5,10,20,40,60,80,100].find(v=>v>=max*1.2)??100;
  return <div className={s.chart} role="group" aria-label={weekly?'Negative share by week':'Red share by month'}>
    <ResponsiveContainer width="100%" height="100%" minWidth={0}>
      <LineChart data={points} margin={{top:14,right:56,bottom:14,left:0}}>
        <CartesianGrid vertical={false} stroke="var(--border)"/>
        <XAxis dataKey="label" tickFormatter={v=>weekly?String(v).slice(0,-5):v} axisLine={false} tickLine={false} minTickGap={22} tickMargin={10}/>
        <YAxis width={49} domain={[0,top]} tickFormatter={v=>v+'%'} axisLine={false} tickLine={false}/>
        <Tooltip content={({active,label,payload})=>{
          const point=payload?.[0]?.payload;
          return active&&point?<div className={s.tip}>{label}<br/><b>{pct(point.red,point.total)}</b> · {point.red} of {point.total}</div>:null;
        }}/>
        <Line type="linear" dataKey="value" name={weekly?'Negative':'Red'} stroke="var(--primary)" strokeWidth={2.3}
          label={({index,x,y})=>index===points.length-1?<text x={Number(x)+9} y={Number(y)+5} fill="var(--primary)" fontWeight="600">
            {pct(points[index].red,points[index].total)}
          </text>:null}
          dot={{r:3.5,fill:'var(--primary)'}} activeDot={{r:5}} connectNulls={false} isAnimationActive={false}/>
      </LineChart>
    </ResponsiveContainer>
  </div>;
}

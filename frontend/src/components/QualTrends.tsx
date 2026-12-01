// Requalification trends: for every room, filter or point of use, test and measured parameter, the worst location of each
// completed requalification against its limit, the trend line and when it would reach the limit. Used in Results
// analysis (all systems) and on a system's Qualification tab.
import { Fragment, useMemo, useState } from "react";
import { LuChevronDown, LuChevronRight, LuTrendingUp } from "react-icons/lu";
import { get } from "../lib/api";
import { useI18n } from "../lib/i18n";
import type { StringKey } from "../lib/strings";
import { Link } from "../lib/router";
import { Badge, LoadError, LoadingRows, useLoad } from "./ui";

type Status = "fail" | "near" | "trend" | "ok";
interface Pt { task_id: string; number: string; performed_date: string; worst: number; mean: number; n: number; fails: number;
  low: number | null; high: number | null; used_pct: number | null }
interface TSeries {
  system: { id: string; code: string; name_en: string };
  subject: { key: string; code: string; name_en: string; role: string; grade: string | null };
  test: { code: string; name: string }; param: { key: string; name: string; unit: string | null };
  points: Pt[]; low: number | null; high: number | null; used_pct: number | null; slope_per_year: number | null;
  fit: { from: string; a: number; b_per_day: number; r2: number } | null; projected_crossing: string | null; status: Status;
}
interface TData { series: TSeries[]; counts: Record<Status, number>; near_pct: number; near_low_pct: number; trend_years: number;
  trend_r2: number; systems: { id: string; code: string }[] }

const TONE: Record<Status, "danger" | "warn" | "brand" | "ok"> = { fail: "danger", near: "warn", trend: "brand", ok: "ok" };
const ORDER: Status[] = ["fail", "near", "trend", "ok"];
export const fmt = (v: number | null | undefined) => {
  if (v == null) return "—";
  const x = Number(v);
  if (Math.abs(x) >= 1000) return Math.round(x).toLocaleString("en-US").replace(/,/g, " ");
  return Number(x.toPrecision(Math.abs(x) < 1 ? 2 : 4)).toString();
};
const limText = (lo: number | null, hi: number | null) =>
  lo != null && hi != null ? `${fmt(lo)} – ${fmt(hi)}` : hi != null ? `≤ ${fmt(hi)}` : lo != null ? `≥ ${fmt(lo)}` : "—";

export function QualTrends({ systemId }: { systemId?: string }) {
  const { t, date } = useI18n();
  const d = useLoad(() => get<TData>(`/api/analysis/qual-trends${systemId ? `?system_id=${systemId}` : ""}`), [systemId]);
  const [show, setShow] = useState<Set<Status>>(new Set(["fail", "near", "trend"]));
  const [sys, setSys] = useState("");
  const [test, setTest] = useState("");
  const [q, setQ] = useState("");
  const [open, setOpen] = useState<string | null>(null);
  const data = d.data;
  const tests = useMemo(() => [...new Set((data?.series ?? []).map((s) => s.test.code))].sort(), [data]);
  if (d.error) return <LoadError error={d.error} onRetry={d.reload} />;
  if (!data) return <LoadingRows rows={4} cols={5} />;
  const attention = data.counts.fail + data.counts.near + data.counts.trend;
  const rows = data.series.filter((s) => show.has(s.status) && (!sys || s.system.id === sys) && (!test || s.test.code === test)
    && (!q || `${s.subject.code} ${s.subject.name_en} ${s.system.code}`.toLowerCase().includes(q.toLowerCase())));
  const toggle = (k: Status) => setShow((v) => { const n = new Set(v); if (n.has(k)) n.delete(k); else n.add(k); return n; });
  const key = (s: TSeries) => `${s.system.id}|${s.subject.key}|${s.test.code}|${s.param.key}`;
  return (
    <div className="stack" style={{ gap: 10 }}>
      <p className="small muted">{t("qtr.lead", { near: data.near_pct, low: data.near_low_pct, years: data.trend_years })}</p>
      {data.series.length === 0 ? <p className="small muted">{t("qtr.none")}</p> : <>
        <div className="toolbar" style={{ padding: 0, gap: 8, flexWrap: "wrap" }}>
          <div className="seg" role="group" aria-label={t("qtr.status")}>
            {ORDER.map((k) => (
              <button key={k} type="button" aria-pressed={show.has(k)} onClick={() => toggle(k)}>
                {t(`qtr.s.${k}` as StringKey)} <span className="cm-count">{data.counts[k]}</span></button>
            ))}
          </div>
          {!systemId && data.systems.length > 1 && <select className="select" aria-label={t("qtr.system")} value={sys} onChange={(e) => setSys(e.target.value)}>
            <option value="">{t("qtr.allSystems")}</option>{data.systems.map((s) => <option key={s.id} value={s.id}>{s.code}</option>)}</select>}
          {tests.length > 1 && <select className="select" aria-label={t("qtr.test")} value={test} onChange={(e) => setTest(e.target.value)}>
            <option value="">{t("qtr.allTests")}</option>{tests.map((c) => <option key={c} value={c}>{c}</option>)}</select>}
          <input className="input" type="search" style={{ maxWidth: 220 }} placeholder={t("qtr.search")} aria-label={t("qtr.search")} value={q} onChange={(e) => setQ(e.target.value)} />
        </div>
        {attention === 0 && show.size === 3 && <p className="small text-ok">{t("qtr.allGood", { n: data.series.length })}</p>}
        {rows.length > 0 && (
          <div className="table-wrap">
            <table className="table cm-qtr">
              <thead><tr><th aria-label={t("qtr.expand")} /><th>{t("qtr.status")}</th><th>{t("qtr.where")}</th>{!systemId && <th>{t("qtr.system")}</th>}
                <th>{t("qtr.what")}</th><th className="num">{t("qtr.last")}</th><th>{t("qtr.limit")}</th><th>{t("qtr.used")}</th><th>{t("qtr.trend")}</th></tr></thead>
              <tbody>
                {rows.map((s) => {
                  const k = key(s), last = s.points[s.points.length - 1], isOpen = open === k;
                  return (
                    <Fragment key={k}>
                      <tr className={`cm-qtr-row ${isOpen ? "open" : ""}`} onClick={() => setOpen(isOpen ? null : k)}>
                        <td><button type="button" className="icon-btn" aria-expanded={isOpen} aria-label={t("qtr.expand")}
                          onClick={(e) => { e.stopPropagation(); setOpen(isOpen ? null : k); }}>{isOpen ? <LuChevronDown /> : <LuChevronRight className="flip-rtl" />}</button></td>
                        <td><Badge tone={TONE[s.status]}>{t(`qtr.s.${s.status}` as StringKey)}</Badge></td>
                        <td><span className="mono-id cell-main">{s.subject.code}</span>{s.subject.grade && s.subject.grade !== "none" && <span className="small subtle"> · {s.subject.grade}</span>}
                          <div className="small subtle">{s.subject.name_en}</div></td>
                        {!systemId && <td><Link to={`/assets/${s.system.id}?tab=qualification`} className="mono-id" onClick={(e) => e.stopPropagation()}>{s.system.code}</Link></td>}
                        <td><span className="mono-id small">{s.test.code}</span><div className="small">{s.param.name}</div></td>
                        <td className="num"><span className={last.fails ? "text-danger" : undefined}>{fmt(last.worst)}</span> <span className="small subtle">{s.param.unit}</span>
                          <div className="small subtle">{date(last.performed_date)}</div></td>
                        <td className="small nowrap">{limText(s.low, s.high)}</td>
                        <td><UseBar pct={s.used_pct} status={s.status} /></td>
                        <td><Spark s={s} />
                          <div className="small subtle">{s.projected_crossing ? t("qtr.reaches", { date: date(s.projected_crossing) })
                            : s.points.length < 3 ? t("qtr.few") : t("qtr.noCross")}</div></td>
                      </tr>
                      {isOpen && <tr className="cm-qtr-detail"><td colSpan={systemId ? 8 : 9}><TrendChart s={s} nearPct={data.near_pct} nearLow={data.near_low_pct} /></td></tr>}
                    </Fragment>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
        {rows.length === 0 && attention > 0 && <p className="small muted">{t("qtr.noMatch")}</p>}
      </>}
    </div>
  );
}

function UseBar({ pct, status }: { pct: number | null; status: Status }) {
  if (pct == null) return <span className="subtle">—</span>;
  const w = Math.max(2, Math.min(100, pct));
  return (
    <span className="cm-use" title={`${pct}%`}>
      <span className="cm-use-track"><span className={`cm-use-fill ${status}`} style={{ width: `${w}%` }} /></span>
      <span className="small num">{Math.round(pct)}%</span>
    </span>
  );
}

function scales(s: TSeries, W: number, H: number, pad: { l: number; r: number; t: number; b: number }, extraEnd?: number) {
  const day = (iso: string) => new Date(`${iso.slice(0, 10)}T00:00:00Z`).getTime() / 86_400_000;
  const xs = s.points.map((p) => day(p.performed_date));
  const x0 = Math.min(...xs), xEnd = Math.max(...xs, extraEnd ?? -Infinity);
  const x1 = xEnd + Math.max(15, (xEnd - x0) * 0.05);
  const vals = s.points.flatMap((p) => [p.worst, p.mean]);
  const lims = [s.low, s.high].filter((v): v is number => v != null);
  let y0 = Math.min(...vals, ...lims), y1 = Math.max(...vals, ...lims);
  if (s.low == null) y0 = Math.min(y0, 0);
  if (y0 === y1) { y0 -= 1; y1 += 1; }
  const p = (y1 - y0) * 0.1;
  const floor0 = s.low == null && y0 >= 0;          // upper limit only: start at zero so the headroom is drawn to scale
  y0 -= p; y1 += p;
  if (floor0) y0 = 0;
  const X = (v: number) => pad.l + ((v - x0) / Math.max(1, x1 - x0)) * (W - pad.l - pad.r);
  const Y = (v: number) => pad.t + (1 - (v - y0) / (y1 - y0)) * (H - pad.t - pad.b);
  return { day, x0, x1, y0, y1, X, Y };
}

function Spark({ s }: { s: TSeries }) {
  const W = 92, H = 26;
  const { day, X, Y } = scales(s, W, H, { l: 2, r: 2, t: 3, b: 3 });
  const path = s.points.map((p, i) => `${i ? "L" : "M"}${X(day(p.performed_date)).toFixed(1)},${Y(p.worst).toFixed(1)}`).join("");
  return (
    <svg className="cm-spark" width={W} height={H} viewBox={`0 0 ${W} ${H}`} aria-hidden>
      {[s.low, s.high].map((v, i) => v != null && <line key={i} x1={0} x2={W} y1={Y(v)} y2={Y(v)} className="lim" />)}
      <path d={path} className={`ln ${s.status}`} />
      {s.points.map((p, i) => <circle key={i} cx={X(day(p.performed_date))} cy={Y(p.worst)} r={i === s.points.length - 1 ? 2.6 : 1.6} className={`pt ${p.fails ? "fail" : s.status}`} />)}
    </svg>
  );
}

function TrendChart({ s, nearPct, nearLow }: { s: TSeries; nearPct: number; nearLow: number }) {
  const { t, date } = useI18n();
  const [hover, setHover] = useState<number | null>(null);
  const W = 640, H = 220, pad = { l: 64, r: 14, t: 12, b: 26 };
  const cross = s.projected_crossing;
  const sc = scales(s, W, H, pad, cross ? new Date(`${cross}T00:00:00Z`).getTime() / 86_400_000 : undefined);
  const { day, X, Y, x1, y0, y1 } = sc;
  const line = (k: "worst" | "mean") => s.points.map((p, i) => `${i ? "L" : "M"}${X(day(p.performed_date)).toFixed(1)},${Y(p[k]).toFixed(1)}`).join("");
  // the acceptable region, and the alert level inside it
  const top = s.high != null ? Y(s.high) : Y(y1), bottom = s.low != null ? Y(s.low) : Y(y0);
  let alert: number[] = [];
  if (s.low != null && s.high != null) { const half = (s.high - s.low) / 2, mid = (s.high + s.low) / 2; alert = [mid + half * nearPct / 100, mid - half * nearPct / 100]; }
  else if (s.high != null) alert = [s.high * nearPct / 100];
  else if (s.low != null) alert = [s.low * (1 + nearLow / 100)];
  let proj: string | null = null, cx = 0, cy = 0;
  if (s.fit && (cross || s.status !== "ok")) {
    const f0 = day(s.fit.from), fx = cross ? day(cross) : day(s.points[s.points.length - 1].performed_date);
    proj = `M${X(f0)},${Y(s.fit.a)}L${X(fx)},${Y(s.fit.a + s.fit.b_per_day * (fx - f0))}`;
    cx = X(fx); cy = Y(s.fit.a + s.fit.b_per_day * (fx - f0));
  }
  const h = hover != null ? s.points[hover] : null;
  const unit = s.param.unit ?? "";
  return (
    <figure className="cm-drift cm-qtr-chart">
      <figcaption>
        <strong>{s.subject.code} · {s.test.code} – {s.test.name}: {s.param.name}{unit ? ` (${unit})` : ""}</strong>
        <span className="small muted">{t("qtr.chartLead", { n: s.points.length })}
          {s.fit && <> · R² {s.fit.r2.toFixed(2)}</>}
          {s.slope_per_year != null && <> · {t("qtr.slope", { v: fmt(s.slope_per_year), u: unit })}</>}</span>
      </figcaption>
      <div className="cm-chart-box">
        <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={`${s.subject.code} ${s.param.name}`} onMouseLeave={() => setHover(null)}>
          <rect x={pad.l} width={W - pad.l - pad.r} y={top} height={Math.max(0, bottom - top)} className="band" />
          {alert.map((v, i) => <line key={i} x1={pad.l} x2={W - pad.r} y1={Y(v)} y2={Y(v)} className="alert" />)}
          {[s.low, s.high].map((v, i) => v != null && (
            <g key={i}><line x1={pad.l} x2={W - pad.r} y1={Y(v)} y2={Y(v)} className="limit" />
              <text x={pad.l - 6} y={Y(v) + 4} className="tick" textAnchor="end">{fmt(v)}</text></g>
          ))}
          {s.low == null && y0 === 0 && <text x={pad.l - 6} y={Y(0) + 4} className="tick" textAnchor="end">0</text>}
          {proj && <path d={proj} className="proj" />}
          {cross && proj && <circle cx={cx} cy={cy} r={5} className="cross" />}
          <path d={line("mean")} className="mean" />
          <path d={line("worst")} className="line" />
          {s.points.map((p, i) => {
            const x = X(day(p.performed_date));
            return (
              <g key={i} onMouseEnter={() => setHover(i)} onFocus={() => setHover(i)} tabIndex={0}>
                <rect x={x - 14} y={pad.t} width={28} height={H - pad.t - pad.b} className="hit" />
                <circle cx={x} cy={Y(p.mean)} r={3} className="meanpt" />
                <circle cx={x} cy={Y(p.worst)} r={4.5} className={`dot ${p.fails ? "out" : ""}`} />
              </g>
            );
          })}
          <text x={pad.l} y={H - 7} className="tick">{date(s.points[0].performed_date)}</text>
          <text x={W - pad.r} y={H - 7} className="tick" textAnchor="end">{date(new Date(x1 * 86_400_000).toISOString())}</text>
        </svg>
        {h && (
          <div className="cm-tip small" style={{ insetInlineStart: `${(X(day(h.performed_date)) / W) * 100}%` }}>
            <strong>{h.number}</strong> · {date(h.performed_date)}
            <div>{t("qtr.worst")}: {fmt(h.worst)} {unit}{h.used_pct != null ? ` (${Math.round(h.used_pct)}%)` : ""}</div>
            <div>{t("qtr.mean")}: {fmt(h.mean)} {unit} · {t("qtr.nLoc", { n: h.n })}</div>
            {h.fails > 0 && <div className="text-danger">{t("qtr.fails", { n: h.fails })}</div>}
          </div>
        )}
      </div>
      <div className="cm-legend small">
        <span><i className="sw dot" />{t("qtr.worst")}</span><span><i className="sw mean" />{t("qtr.mean")}</span>
        <span><i className="sw band" />{t("qtr.accept")}</span><span><i className="sw alert" />{t("qtr.alert")}</span>
        {proj && <span><i className="sw proj" />{t("qtr.projection")}</span>}
        <span className="subtle">{cross ? t("qtr.reaches", { date: date(cross) }) : ""}</span>
      </div>
    </figure>
  );
}

export function QualTrendsPanel({ systemId }: { systemId: string }) {
  const { t } = useI18n();
  return (
    <section className="panel cm-sec">
      <div className="panel-head"><h3><LuTrendingUp aria-hidden /> {t("qtr.title")}</h3></div>
      <QualTrends systemId={systemId} />
    </section>
  );
}

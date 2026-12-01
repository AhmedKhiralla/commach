// System risk assessment (FMEA) for a qualification system: AHU and the rooms it serves, LAF unit, compressed air,
// nitrogen, pure steam, storage area. Each failure mode is scored and linked to the protocol tests that find it; the
// proposal follows the grades served and the highest risk; a significant failure mode no test finds blocks approval.
import { useEffect, useMemo, useState } from "react";
import { LuArrowLeft, LuChevronDown, LuChevronRight, LuFilePlus2, LuPlus, LuPrinter, LuSave, LuSignature, LuTrash2, LuTriangleAlert } from "react-icons/lu";
import { Badge, Button, Confirm, Dialog, Notice, TextField, errorText, useToast } from "../components/ui";
import { SignDialog, VerdictBadge, useDay, useEvery, type Verdict } from "../components/work";
import { del, patch, post } from "../lib/api";
import { useI18n } from "../lib/i18n";
import { Link, navigate } from "../lib/router";
import type { StringKey } from "../lib/strings";
import { nameOf } from "../lib/types";

type Crit = "critical" | "major" | "minor" | "non_gmp";
type Unit = "day" | "week" | "month" | "year";
const CRITS: Crit[] = ["critical", "major", "minor", "non_gmp"];
const CRIT_TONE: Record<Crit, "danger" | "warn" | "brand" | undefined> = { critical: "danger", major: "warn", minor: "brand", non_gmp: undefined };
const MONTHS: Record<Unit, number> = { day: 1 / 30.4375, week: 7 / 30.4375, month: 1, year: 12 };
const months = (v: number | null, u: Unit | null) => (v && u ? v * MONTHS[u] : null);

export interface Mode { key?: string | null; mode: string; effect: string | null; cause: string | null; controls: string | null; tests: string[];
  severity: number | null; occurrence: number | null; detectability: number | null; action: string | null; rpn?: number | null }
interface Proposal { criticality: Crit; interval_value: number; interval_unit: Unit; rpn: number | null; why: string }
export interface SRA {
  id: string; number: string; version: number; status: "draft" | "approved" | "superseded"; asset_id: string; kind: "system";
  measures: string | null; products: string | null; controls: string | null; failure_modes: Mode[];
  criticality: Crit | null; interval_value: number | null; interval_unit: Unit | null; rationale: string | null; review_months: number;
  review_due: string | null; approved_at: string | null; approved_by_name: string | null; change_reason: string | null; created_by_name: string | null;
  rpn: number | null; proposal: Proposal | null; differs: string[]; flags: string[]; oot_since: string[];
  coverage: { uncovered: number[]; unjustified: string[]; not_in_protocol: string[] };
  asset: { id: string; code: string; name_en: string; name_ar: string | null; gmp_criticality: Crit; class_name_en: string; site_code: string; location_code: string | null };
  context: {
    schedule: { interval_value: number; interval_unit: Unit; template_code: string | null; template_version: number | null; template_title: string | null } | null;
    protocol_tests: { code: string; name: string; level: string }[]; rooms: { code: string; name_en: string; grade: string | null }[]; grades: string[];
    filters: number; points: number; history: { id: string; number: string; performed_date: string; verdict: Verdict; failed_tests: string[] }[];
    trends: { status: string; subject: string; test: string; param: string; used_pct: number | null; projected_crossing: string | null }[];
    hints: Record<string, { min: number; why: string }>; system_type: string | null; role: string;
  };
  scale: Record<"severity" | "occurrence" | "detectability", Record<string, string>>;
  versions: { id: string; version: number; status: SRA["status"]; approved_at: string | null }[];
  signature: { user_name: string; user_email: string; signed_at: string; statement: string; record_hash: string; reason: string | null } | null;
  can_edit: boolean; can_approve: boolean; can_new_version: boolean;
}
interface Form { measures: string; products: string; controls: string; failure_modes: Mode[]; criticality: Crit | null;
  interval_value: number | null; interval_unit: Unit | null; rationale: string; review_months: number }

const rpnOf = (m: Mode) => (m.severity && m.occurrence && m.detectability ? m.severity * m.occurrence * m.detectability : null);
const significant = (m: Mode) => (m.severity ?? 0) >= 4 || (rpnOf(m) ?? 0) >= 18;

// the same rules as app/risk_system.py, so the proposal follows the scores as they are typed
function propose(modes: Mode[], grades: string[], systemType: string | null): Proposal | null {
  const scored = modes.filter((m) => rpnOf(m));
  if (!scored.length) return null;
  const top = Math.max(...scored.map((m) => rpnOf(m)!));
  const smax = Math.max(...scored.map((m) => m.severity!));
  const omax = Math.max(...scored.map((m) => m.occurrence!));
  const ab = grades.some((g) => g === "A" || g === "B"), cd = grades.some((g) => g === "C" || g === "D");
  const crit: Crit = ab || smax === 5 ? "critical" : cd || smax >= 4 || top >= 18 ? "major" : "minor";
  let m = ab ? 6 : cd ? 12 : systemType === "hvac" ? 24 : 12;
  if (top >= 48 && m > 6) m = 6;
  if (omax >= 4) m = Math.max(3, Math.floor(m / 2));
  return m % 12 === 0 && m >= 24 ? { criticality: crit, interval_value: m / 12, interval_unit: "year", rpn: top, why: "" }
    : { criticality: crit, interval_value: m, interval_unit: "month", rpn: top, why: "" };
}

const toForm = (x: SRA): Form => ({ measures: x.measures ?? "", products: x.products ?? "", controls: x.controls ?? "",
  failure_modes: x.failure_modes.map((m) => ({ ...m, tests: [...(m.tests ?? [])] })), criticality: x.criticality,
  interval_value: x.interval_value, interval_unit: x.interval_unit, rationale: x.rationale ?? "", review_months: x.review_months });

export function SystemRiskPage({ x, setData }: { x: SRA; setData: (r: SRA) => void }) {
  const { t, lang, dateTime } = useI18n();
  const toast = useToast();
  const day = useDay();
  const every = useEvery();
  const [f, setF] = useState<Form>(() => toForm(x));
  const [dirty, setDirty] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [open, setOpen] = useState<Set<number>>(new Set());
  const [signing, setSigning] = useState(false);
  const [applyCrit, setApplyCrit] = useState(true);
  const [revising, setRevising] = useState(false);
  const [reviseReason, setReviseReason] = useState("");
  const [discarding, setDiscarding] = useState(false);
  useEffect(() => { setF(toForm(x)); setDirty(false); }, [x]);
  const cx = x.context;
  const codes = useMemo(() => new Set(cx.protocol_tests.map((p) => p.code)), [cx.protocol_tests]);
  const prop = useMemo(() => propose(f.failure_modes, cx.grades, cx.system_type), [f.failure_modes, cx.grades, cx.system_type]);
  const edit = x.can_edit;
  const a = x.asset;
  const set = <K extends keyof Form>(k: K, v: Form[K]) => { setF((p) => ({ ...p, [k]: v })); setDirty(true); };
  const setMode = (i: number, patchM: Partial<Mode>) => set("failure_modes", f.failure_modes.map((m, j) => (j === i ? { ...m, ...patchM } : m)));
  const differs: string[] = [];
  if (prop && f.criticality && f.criticality !== prop.criticality) differs.push("criticality");
  if (prop && f.interval_value && Math.abs((months(f.interval_value, f.interval_unit) ?? 0) - (months(prop.interval_value, prop.interval_unit) ?? 0)) > 0.01) differs.push("interval");
  const uncovered = f.failure_modes.map((m, i) => ({ m, i })).filter(({ m }) => significant(m) && !m.tests.some((c) => codes.has(c)) && !(m.action ?? "").trim()).map(({ i }) => i);
  const used = new Set(f.failure_modes.flatMap((m) => m.tests));
  const unjustified = cx.protocol_tests.filter((p) => !used.has(p.code));
  const todo: string[] = [];
  if (x.status === "draft") {
    if (!f.measures.trim()) todo.push("measures");
    if (!f.criticality) todo.push("criticality");
    if (!f.interval_value) todo.push("interval");
    if (!f.failure_modes.length) todo.push("failure_modes");
    if (f.failure_modes.some((m) => !rpnOf(m))) todo.push("mode_scores");
    if (uncovered.length) todo.push("uncovered");
    if (differs.length && !f.rationale.trim()) todo.push("rationale");
  }
  const top = f.failure_modes.reduce((n, m) => Math.max(n, rpnOf(m) ?? 0), 0) || null;
  const save = async () => {
    setBusy("save"); setErr(null);
    try {
      const out = await patch<SRA>(`/api/risk/${x.id}`, {
        measures: f.measures.trim() || null, products: f.products.trim() || null, controls: f.controls.trim() || null,
        criticality: f.criticality, interval_value: f.interval_value || null, interval_unit: f.interval_value ? f.interval_unit ?? "month" : null,
        rationale: f.rationale.trim() || null, review_months: f.review_months,
        failure_modes: f.failure_modes.filter((m) => m.mode.trim()).map(({ rpn: _r, ...m }) => ({ ...m, mode: m.mode.trim() })) });
      setData(out); toast(t("list.saved")); return out;
    } catch (e) { setErr(errorText(e, t)); throw e; } finally { setBusy(null); }
  };
  const revise = async () => {
    setBusy("revise");
    try { const out = await post<SRA>(`/api/assets/${x.asset_id}/risk`, { change_reason: reviseReason.trim() }); setRevising(false); navigate(`/qualification/risk/${out.id}`); }
    catch (e) { setErr(errorText(e, t)); } finally { setBusy(null); }
  };
  const toggle = (i: number) => setOpen((s) => { const n = new Set(s); if (n.has(i)) n.delete(i); else n.add(i); return n; });
  const hintFor = (m: Mode) => m.tests.map((c) => cx.hints[c] ? { code: c, ...cx.hints[c] } : null).filter(Boolean).sort((p, q) => q!.min - p!.min)[0] ?? null;
  const tone = (r: number | null) => (!r ? undefined : r >= 48 ? "danger" : r >= 18 ? "warn" : "ok");
  const sch = cx.schedule;
  return (
    <>
      <Link to="/qualification/risk" className="back-link"><LuArrowLeft className="flip-rtl" aria-hidden /> {t("sra.title")}</Link>
      <div className="page-head">
        <div className="titles">
          <div className="row wrap" style={{ gap: 8 }}>
            <span className="mono-id cm-code">{x.number} · {t("ra.version", { v: x.version })}</span>
            <Badge tone={x.status === "approved" ? "ok" : x.status === "draft" ? "warn" : undefined} dot>{t(`ra.status.${x.status}` as StringKey)}</Badge>
            {x.flags.map((fl) => <Badge key={fl} tone={fl === "oot_since" || fl === "review_due" ? "danger" : "warn"}>{t(`sra.flag.${fl}` as StringKey)}</Badge>)}
          </div>
          <h1><Link to={`/assets/${a.id}?tab=risk`} className="mono-id">{a.code}</Link> · {nameOf(a, lang)}</h1>
          <p className="small muted">{t("sra.kindLine")} · {a.class_name_en}{a.location_code && <> · {a.location_code}</>} · {a.site_code}</p>
        </div>
        <div className="actions row wrap">
          {edit && <Button icon={<LuSave />} busy={busy === "save"} disabled={!dirty} onClick={() => save().catch(() => {})}>{t("ra.save")}</Button>}
          {x.can_approve && <Button variant="primary" icon={<LuSignature />} disabled={todo.length > 0} onClick={() => setSigning(true)}>{t("ra.approve")}</Button>}
          {x.can_new_version && <Button icon={<LuFilePlus2 />} onClick={() => setRevising(true)}>{t("ra.newVersion")}</Button>}
          <Button icon={<LuPrinter />} onClick={() => window.open(`/api/risk/${x.id}/pdf`, "_blank", "noopener")}>{t("ra.print")}</Button>
          {edit && <Button variant="ghost" icon={<LuTrash2 />} onClick={() => setDiscarding(true)}>{t("ra.discard")}</Button>}
        </div>
      </div>
      {err && <Notice tone="danger">{err}</Notice>}
      {x.signature && <div className="sign-record small"><strong><LuSignature aria-hidden /> {t("ra.approved", { name: x.signature.user_name, date: dateTime(x.signature.signed_at) })}</strong> &lt;{x.signature.user_email}&gt;
        {x.signature.reason && <> · {x.signature.reason}</>}
        <div className="subtle">“{x.signature.statement}”</div><div className="subtle mono-id">SHA-256 {x.signature.record_hash}</div></div>}
      {!x.signature && x.approved_at && <div className="sign-record small"><strong><LuSignature aria-hidden /> {t("ra.approved", { name: x.approved_by_name ?? "", date: dateTime(x.approved_at) })}</strong></div>}
      {x.flags.includes("oot_since") && <Notice tone="danger">{t("sra.flag.oot_since")}: {x.oot_since.join(", ")}. {t("sra.reviseHint")}</Notice>}
      {x.flags.includes("adverse_trend") && <Notice tone="warn">{t("sra.trendHint")}</Notice>}
      {x.change_reason && <p className="small muted">{t("ra.basedOn", { reason: x.change_reason })}</p>}
      {todo.length > 0 && (x.can_approve || edit) && (
        <Notice tone="warn"><strong>{t("ra.missing")}</strong><ul className="cm-man-warn">{todo.map((k) => <li key={k}>{t(`sra.miss.${k}` as StringKey)}</li>)}</ul></Notice>
      )}

      <div className="cm-task-grid">
        <div className="stack">
          <section className="panel">
            <div className="panel-head"><h3>{t("sra.sec.scope")}</h3></div>
            <div className="panel-body stack">
              <TA id="measures" label={t("sra.measures")} value={f.measures} edit={edit} rows={2} onChange={(v) => set("measures", v)} />
              <TA id="products" label={t("sra.products")} value={f.products} edit={edit} onChange={(v) => set("products", v)} />
              <TA id="controls" label={t("sra.controls")} value={f.controls} edit={edit} rows={2} onChange={(v) => set("controls", v)} />
            </div>
          </section>

          <section className="panel">
            <div className="panel-head"><h3>{t("sra.sec.fmea")}</h3>
              <span className="small muted">{t("sra.fmeaSummary", { n: f.failure_modes.length, top: top ?? "—" })}</span>
              <span className="spacer" />
              {edit && <Button size="sm" icon={<LuPlus />} onClick={() => { set("failure_modes", [...f.failure_modes, { mode: "", effect: "", cause: "", controls: "", tests: [],
                severity: null, occurrence: null, detectability: null, action: "" }]); setOpen((s) => new Set(s).add(f.failure_modes.length)); }}>{t("sra.addMode")}</Button>}
            </div>
            <p className="panel-body small muted" style={{ paddingBottom: 0 }}>{t("sra.fmeaLead")}</p>
            <div className="panel-body stack" style={{ gap: 8 }}>
              {f.failure_modes.map((m, i) => {
                const r = rpnOf(m);
                const h = hintFor(m);
                const isOpen = open.has(i) || !m.mode;
                const unc = uncovered.includes(i);
                return (
                  <div key={i} className={`cm-fm ${unc ? "unc" : ""}`}>
                    <div className="cm-fm-head">
                      <button type="button" className="icon-btn" aria-expanded={isOpen} aria-label={t("sra.details")} onClick={() => toggle(i)}>
                        {isOpen ? <LuChevronDown /> : <LuChevronRight className="flip-rtl" />}</button>
                      <span className="small subtle num">{i + 1}</span>
                      {edit ? <input className="input grow" aria-label={t("sra.mode")} placeholder={t("sra.mode")} value={m.mode} maxLength={300} onChange={(e) => setMode(i, { mode: e.target.value })} />
                        : <strong className="grow">{m.mode}</strong>}
                      {(["severity", "occurrence", "detectability"] as const).map((k) => (
                        <label key={k} className="cm-fm-score" title={m[k] ? x.scale[k][String(m[k])] : t(`ra.${k}` as StringKey)}>
                          <span className="small subtle">{t(`sra.${k}` as StringKey)}</span>
                          <select className="select" value={m[k] ?? ""} disabled={!edit} aria-label={t(`ra.${k}` as StringKey)}
                            onChange={(e) => setMode(i, { [k]: e.target.value ? Number(e.target.value) : null })}>
                            <option value="">—</option>{[1, 2, 3, 4, 5].map((n) => <option key={n} value={n}>{n}</option>)}</select>
                        </label>
                      ))}
                      <Badge tone={tone(r)}>RPN {r ?? "—"}</Badge>
                      {edit && <Button size="sm" variant="ghost" iconOnly icon={<LuTrash2 />} aria-label={t("sra.removeMode")}
                        onClick={() => set("failure_modes", f.failure_modes.filter((_, j) => j !== i))} />}
                    </div>
                    <div className="cm-fm-sub small">
                      <span className="muted">{t("sra.foundBy")}:</span>{" "}
                      {m.tests.length ? m.tests.map((c) => <span key={c} className={`mono-id cm-fm-test ${codes.has(c) ? "" : "off"}`} title={codes.has(c) ? undefined : t("sra.notInProtocol")}>{c}</span>)
                        : <span className={unc ? "text-danger" : "subtle"}>{unc ? t("sra.noTest") : "—"}</span>}
                      {h && (m.occurrence ?? 0) < h.min && <span className="text-danger"> · <LuTriangleAlert aria-hidden /> {t("sra.hint", { code: h.code, why: h.why, min: h.min })}</span>}
                      {h && (m.occurrence ?? 0) >= h.min && <span className="muted"> · {t("sra.hintOk", { code: h.code, why: h.why })}</span>}
                    </div>
                    {isOpen && (
                      <div className="cm-fm-body">
                        <TA id={`eff${i}`} label={t("sra.effect")} value={m.effect ?? ""} edit={edit} rows={2} onChange={(v) => setMode(i, { effect: v })} />
                        <TA id={`cause${i}`} label={t("sra.cause")} value={m.cause ?? ""} edit={edit} rows={2} onChange={(v) => setMode(i, { cause: v })} />
                        <TA id={`ctl${i}`} label={t("sra.modeControls")} value={m.controls ?? ""} edit={edit} rows={2} onChange={(v) => setMode(i, { controls: v })} />
                        <div className="field"><span className="field-label">{t("sra.tests")}</span>
                          <div className="row wrap" style={{ gap: "4px 12px" }}>
                            {cx.protocol_tests.map((p) => (
                              <label key={p.code} className="small row" style={{ gap: 4 }} title={p.name}>
                                <input type="checkbox" disabled={!edit} checked={m.tests.includes(p.code)}
                                  onChange={() => setMode(i, { tests: m.tests.includes(p.code) ? m.tests.filter((c) => c !== p.code) : [...m.tests, p.code] })} />
                                <span className="mono-id">{p.code}</span></label>
                            ))}
                            {!cx.protocol_tests.length && <span className="small subtle">{t("sra.noProtocol")}</span>}
                          </div></div>
                        <TA id={`act${i}`} label={t("sra.action")} value={m.action ?? ""} edit={edit} rows={2} onChange={(v) => setMode(i, { action: v })} />
                        <p className="small subtle">{(["severity", "occurrence", "detectability"] as const).map((k) => m[k] ? `${t(`sra.${k}` as StringKey)} ${m[k]}: ${x.scale[k][String(m[k])]}` : null).filter(Boolean).join(" · ")}</p>
                      </div>
                    )}
                  </div>
                );
              })}
              {unjustified.length > 0 && <p className="small muted">{t("sra.unjustified")} {unjustified.map((p) => <span key={p.code} className="mono-id cm-fm-test">{p.code}</span>)}</p>}
            </div>
          </section>

          <section className="panel">
            <div className="panel-head"><h3>{t("ra.sec.conclusion")}</h3></div>
            <div className="panel-body stack">
              <div className="cm-ra-prop">
                <span className="small muted">{t("ra.proposal")}</span>
                {prop ? <div className="row wrap" style={{ gap: 8 }}>
                  <Badge tone={CRIT_TONE[prop.criticality]}>{t(`crit.${prop.criticality}` as StringKey)}</Badge>
                  <strong>{every(prop.interval_value, prop.interval_unit)}</strong>
                  {edit && differs.length > 0 && <Button size="sm" onClick={() => { setF({ ...f, criticality: prop.criticality, interval_value: prop.interval_value, interval_unit: prop.interval_unit }); setDirty(true); }}>{t("ra.useProposal")}</Button>}
                </div> : <span className="small subtle">{t("sra.proposalNone")}</span>}
                {!dirty && x.proposal?.why && <p className="small muted">{x.proposal.why}</p>}
              </div>
              <p className="small subtle">{t("sra.rules")}</p>
              <div className="field">
                <span className="field-label">{t("ra.criticality")}</span>
                <div className="seg" role="group" aria-label={t("ra.criticality")}>
                  {CRITS.map((c) => <button key={c} type="button" disabled={!edit} aria-pressed={f.criticality === c} onClick={() => set("criticality", c)}>{t(`crit.${c}` as StringKey)}</button>)}
                </div>
              </div>
              <div className="grid-2">
                <div className="field">
                  <label htmlFor="sra-iv">{t("sra.interval")}</label>
                  <div className="row" style={{ gap: 6 }}>
                    <input id="sra-iv" className="input" type="number" min={1} max={3650} style={{ maxWidth: 100 }} value={f.interval_value ?? ""} disabled={!edit}
                      onChange={(e) => { const n = e.target.value ? Number(e.target.value) : null; setF({ ...f, interval_value: n, interval_unit: n ? (f.interval_unit ?? "month") : null }); setDirty(true); }} />
                    <select className="select" aria-label={t("sra.interval")} value={f.interval_unit ?? "month"} disabled={!edit} onChange={(e) => set("interval_unit", e.target.value as Unit)}>
                      {(["day", "week", "month", "year"] as const).map((u) => <option key={u} value={u}>{t(`unit.${u}` as StringKey)}</option>)}
                    </select>
                  </div>
                  {sch && <div className={`small ${x.flags.includes("interval_differs") ? "text-warn" : "muted"}`}>{t("ra.schedule", { every: every(sch.interval_value, sch.interval_unit) })}</div>}
                </div>
                <div className="field">
                  <label htmlFor="sra-rv">{t("ra.review_months")}</label>
                  <input id="sra-rv" className="input" type="number" min={6} max={120} style={{ maxWidth: 100 }} value={f.review_months} disabled={!edit}
                    onChange={(e) => set("review_months", Number(e.target.value) || 36)} />
                  {x.review_due && <div className="small muted">{day(x.review_due)}</div>}
                </div>
              </div>
              {edit && differs.length > 0 && <Notice tone="warn">{t("ra.rationaleNeeded", { what: differs.map((d) => t(`ra.differs.${d}` as StringKey)).join(", ") })}</Notice>}
              <TA id="rationale" label={t("ra.rationale")} value={f.rationale} edit={edit} onChange={(v) => set("rationale", v)} />
            </div>
          </section>
          {x.created_by_name && <p className="small subtle">{t("ra.by", { name: x.created_by_name })}</p>}
        </div>

        <aside className="stack">
          <section className="panel">
            <div className="panel-head"><h3>{t("sra.side.serves")}</h3></div>
            <div className="panel-body stack" style={{ gap: 6 }}>
              {cx.rooms.length ? <ul className="plain-list small" style={{ margin: 0 }}>{cx.rooms.map((r) => (
                <li key={r.code} className="row" style={{ gap: 6 }}><span className="mono-id">{r.code}</span><span className="grow muted">{r.name_en}</span>
                  {r.grade && r.grade !== "none" && <Badge tone={r.grade === "A" || r.grade === "B" ? "brand" : undefined}>{r.grade}</Badge>}</li>))}</ul>
                : <span className="small subtle">{t("sra.side.noRooms")}</span>}
              <div className="small muted">{[cx.filters ? t("sra.side.filters", { n: cx.filters }) : null, cx.points ? t("sra.side.points", { n: cx.points }) : null].filter(Boolean).join(" · ")}</div>
              <div className="small"><span className="muted">{t("sra.side.protocol")}:</span> {sch?.template_code ? <span className="mono-id">{sch.template_code} v{sch.template_version}</span> : "—"}
                {sch && <> · {every(sch.interval_value, sch.interval_unit)}</>}</div>
            </div>
          </section>
          <section className="panel">
            <div className="panel-head"><h3>{t("sra.side.history")}</h3></div>
            {cx.history.length === 0 ? <div className="panel-body small subtle">{t("sra.side.noHistory")}</div> : (
              <ul className="plain-list panel-body small" style={{ margin: 0 }}>
                {cx.history.map((h) => (
                  <li key={h.id} className="row wrap" style={{ gap: 8, justifyContent: "space-between" }}>
                    <Link to={`/qualification/tasks/${h.id}`} className="mono-id">{h.number}</Link><span className="subtle">{day(h.performed_date)}</span><VerdictBadge verdict={h.verdict} />
                    {h.failed_tests.length > 0 && <div className="small text-danger" style={{ flexBasis: "100%" }}>{t("sra.side.failed", { tests: h.failed_tests.join(", ") })}</div>}
                  </li>
                ))}
              </ul>
            )}
          </section>
          <section className="panel">
            <div className="panel-head"><h3>{t("sra.side.trends")}</h3><span className="spacer" /><Link to={`/assets/${a.id}?tab=qualification`} className="small">{t("sra.side.trendsLink")}</Link></div>
            {cx.trends.length === 0 ? <div className="panel-body small subtle">{t("sra.side.noTrends")}</div> : (
              <ul className="plain-list panel-body small" style={{ margin: 0 }}>
                {cx.trends.map((tr, i) => (
                  <li key={i} className="stack" style={{ gap: 2 }}>
                    <div className="row wrap" style={{ gap: 6 }}><span className="mono-id nowrap">{tr.subject} · {tr.test}</span>
                      <Badge tone={tr.status === "fail" ? "danger" : tr.status === "near" ? "warn" : "brand"}>{t(`qtr.s.${tr.status}` as StringKey)}</Badge></div>
                    <div className="subtle">{tr.param}{tr.used_pct != null ? ` · ${Math.round(tr.used_pct)}%` : ""}{tr.projected_crossing ? ` · ${t("qtr.reaches", { date: day(tr.projected_crossing) })}` : ""}</div></li>
                ))}
              </ul>
            )}
          </section>
          {x.versions.length > 1 && (
            <section className="panel">
              <div className="panel-head"><h3>{t("ra.side.versions")}</h3></div>
              <ul className="plain-list panel-body small" style={{ margin: 0 }}>
                {x.versions.map((v) => (
                  <li key={v.id} className="row" style={{ gap: 8, justifyContent: "space-between" }}>
                    {v.id === x.id ? <strong>{t("ra.version", { v: v.version })}</strong> : <Link to={`/qualification/risk/${v.id}`}>{t("ra.version", { v: v.version })}</Link>}
                    <Badge tone={v.status === "approved" ? "ok" : v.status === "draft" ? "warn" : undefined}>{t(`ra.status.${v.status}` as StringKey)}</Badge>
                    <span className="subtle">{v.approved_at ? day(v.approved_at.slice(0, 10)) : ""}</span>
                  </li>
                ))}
              </ul>
            </section>
          )}
        </aside>
      </div>

      {signing && (
        <SignDialog title={`${t("ra.approve")} · ${x.number} ${t("ra.version", { v: x.version })}`} meaning="risk_approved" onClose={() => setSigning(false)}
          onSign={async (v) => {
            if (dirty) await save();
            setData(await post<SRA>(`/api/risk/${x.id}/approve`, { ...v, reason: v.reason || null, apply_criticality: applyCrit }));
          }}>
          {f.criticality && f.criticality !== a.gmp_criticality && (
            <label className="row small" style={{ gap: 8 }}>
              <input type="checkbox" checked={applyCrit} onChange={(e) => setApplyCrit(e.target.checked)} />
              {t("ra.applyCrit", { crit: t(`crit.${f.criticality}` as StringKey), now: t(`crit.${a.gmp_criticality}` as StringKey) })}
            </label>
          )}
        </SignDialog>
      )}
      {revising && (
        <Dialog title={t("ra.newVersion")} onClose={() => setRevising(false)} footer={<>
          <Button onClick={() => setRevising(false)}>{t("common.cancel")}</Button>
          <Button variant="primary" busy={busy === "revise"} disabled={reviseReason.trim().length < 3} onClick={revise}>{t("ra.newVersion")}</Button>
        </>}>
          <TextField label={t("ra.newVersionReason")} value={reviseReason} onChange={setReviseReason} maxLength={500} />
        </Dialog>
      )}
      {discarding && (
        <Confirm title={t("ra.discard")} body={t("ra.discardBody")} confirmLabel={t("ra.discard")} danger onClose={() => setDiscarding(false)}
          onConfirm={async () => {
            const r = await del<{ asset_id: string }>(`/api/risk/${x.id}`);
            toast(t("ra.discarded"));
            const prev = x.versions.find((v) => v.status === "approved");
            navigate(prev ? `/qualification/risk/${prev.id}` : `/assets/${r.asset_id}?tab=risk`);
          }} />
      )}
    </>
  );
}

function TA({ id, label, value, edit, onChange, rows = 3 }: { id: string; label: string; value: string; edit: boolean; onChange: (v: string) => void; rows?: number }) {
  return (
    <div className="field">
      <label htmlFor={`sra-${id}`}>{label}</label>
      <textarea id={`sra-${id}`} className="textarea" rows={rows} value={value} disabled={!edit} maxLength={8000} onChange={(e) => onChange(e.target.value)} />
    </div>
  );
}

// Instrument risk assessments: the plant register of assessments, the editor (with an AI first draft), QA approval,
// versions, and the asset's risk tab.
import { useEffect, useMemo, useState, type ReactNode } from "react";
import { LuArrowLeft, LuCopy, LuFilePlus2, LuPlus, LuPrinter, LuSave, LuShieldCheck, LuSignature, LuSparkles, LuTrash2, LuTriangleAlert } from "react-icons/lu";
import { Badge, Button, Confirm, Dialog, Empty, LoadError, LoadingRows, Notice, PageHead, TextField, errorText, useLoad, useToast } from "../components/ui";
import { SignDialog, VerdictBadge, useDay, useEvery, type Verdict } from "../components/work";
import { del, get, patch, post } from "../lib/api";
import { useI18n } from "../lib/i18n";
import { Link, navigate } from "../lib/router";
import { useSession } from "../lib/session";
import type { StringKey } from "../lib/strings";
import { nameOf } from "../lib/types";
import { SystemRiskPage, type SRA } from "./SystemRisk";

type Crit = "critical" | "major" | "minor" | "non_gmp";
type Unit = "day" | "week" | "month" | "year";
type State = "approved" | "review" | "draft" | "none";
type Flag = "review_due" | "oot_since" | "criticality_differs" | "interval_differs" | "adverse_trend";
const USES = ["product_contact", "process_control", "qc_release", "environment", "utility", "support", "non_gmp"] as const;
const CRITS: Crit[] = ["critical", "major", "minor", "non_gmp"];
const CRIT_TONE: Record<Crit, "danger" | "warn" | "brand" | undefined> = { critical: "danger", major: "warn", minor: "brand", non_gmp: undefined };
const STATE_TONE: Record<State, "ok" | "warn" | "danger" | "brand"> = { approved: "ok", review: "danger", draft: "warn", none: "brand" };

interface Row {
  asset_id: string; code: string; name_en: string; name_ar: string | null; site_code: string; gmp_criticality: Crit;
  class_name_en: string; class_name_ar: string | null; id: string | null; number: string | null; version: number | null;
  criticality: Crit | null; rpn: number | null; interval_value: number | null; interval_unit: Unit | null; review_due: string | null;
  draft_id: string | null; draft_version: number | null; sch_value: number | null; sch_unit: Unit | null; state: State; flags: Flag[];
}
interface Param { parameter: string; points: string | null; unit: string | null; tolerance: string | null; requirement: string | null; rationale: string | null }
interface Proposal { criticality: Crit; interval_value: number; interval_unit: Unit; rpn: number | null; why: string }
interface RA {
  id: string; number: string; version: number; status: "draft" | "approved" | "superseded"; asset_id: string;
  measures: string | null; use_area: (typeof USES)[number] | null; products: string | null; failure_effect: string | null; controls: string | null;
  severity: number | null; occurrence: number | null; detectability: number | null;
  severity_reason: string | null; occurrence_reason: string | null; detectability_reason: string | null;
  criticality: Crit | null; interval_value: number | null; interval_unit: Unit | null; parameters: Param[]; rationale: string | null;
  review_months: number; review_due: string | null; approved_at: string | null; approved_by_name: string | null; change_reason: string | null; created_by_name: string | null;
  rpn: number | null; proposal: Proposal | null; differs: ("criticality" | "interval")[]; flags: Flag[]; oot_since: string[];
  asset: { id: string; code: string; name_en: string; name_ar: string | null; gmp_criticality: Crit; class_name_en: string; manufacturer: string | null;
    model: string | null; serial_no: string | null; range_min: number | null; range_max: number | null; unit: string | null; resolution: string | null;
    location_code: string | null; line_code: string | null; parent_code: string | null; site_code: string };
  context: { schedule: { interval_value: number; interval_unit: Unit; template_code: string | null; template_version: number | null } | null;
    template_points: { seq: number; parameter: string; nominal: number; unit: string | null; tolerance: string }[];
    history: { id: string; number: string; performed_date: string; verdict: Verdict }[]; deviations: number; occurrence_hint: number | null };
  versions: { id: string; version: number; status: RA["status"]; approved_at: string | null; approved_by_name: string | null; change_reason: string | null }[];
  signature: { user_name: string; user_email: string; signed_at: string; statement: string; record_hash: string; reason: string | null } | null;
  ai: { model: string; changed_fields: Record<string, unknown> | null; reviewed_by_name: string | null } | null;
  can_edit: boolean; can_approve: boolean; can_new_version: boolean;
}
type Form = Pick<RA, "measures" | "use_area" | "products" | "failure_effect" | "controls" | "severity" | "occurrence" | "detectability"
  | "severity_reason" | "occurrence_reason" | "detectability_reason" | "criticality" | "interval_value" | "interval_unit" | "parameters" | "rationale" | "review_months">;
const FORM_KEYS: (keyof Form)[] = ["measures", "use_area", "products", "failure_effect", "controls", "severity", "occurrence", "detectability",
  "severity_reason", "occurrence_reason", "detectability_reason", "criticality", "interval_value", "interval_unit", "parameters", "rationale", "review_months"];

// The same rules as the server (app/risk.py), so the proposal follows the scores as they are typed.
function propose(use: string | null, s: number | null, o: number | null, d: number | null): Proposal | null {
  if (use === "non_gmp") return { criticality: "non_gmp", interval_value: 36, interval_unit: "month", rpn: s && o && d ? s * o * d : null, why: "" };
  if (!s || !o || !d) return null;
  const rpn = s * o * d;
  const crit: Crit = s === 5 || rpn >= 48 ? "critical" : s >= 3 || rpn >= 18 ? "major" : "minor";
  let m = { critical: 6, major: 12, minor: 24, non_gmp: 36 }[crit];
  if (o >= 4) m = Math.max(3, Math.floor(m / 2));
  return m % 12 === 0 && m >= 24 ? { criticality: crit, interval_value: m / 12, interval_unit: "year", rpn, why: "" }
    : { criticality: crit, interval_value: m, interval_unit: "month", rpn, why: "" };
}
const MONTHS: Record<Unit, number> = { day: 1 / 30.4375, week: 7 / 30.4375, month: 1, year: 12 };
const months = (v: number | null, u: Unit | null) => (v && u ? v * MONTHS[u] : null);

function missing(f: Form, differs: string[]): string[] {
  const out: string[] = [];
  (["measures", "use_area", "failure_effect", "severity", "occurrence", "detectability", "criticality"] as const).forEach((k) => { if (!f[k]) out.push(k); });
  if (f.use_area !== "non_gmp") {
    if (!f.products) out.push("products");
    if (!f.interval_value) out.push("interval");
    if (!f.parameters.length) out.push("parameters");
  }
  if (differs.length && !f.rationale) out.push("rationale");
  return out;
}

function FlagBadges({ flags, sys }: { flags: Flag[]; sys?: boolean }) {
  const { t } = useI18n();
  return <>{flags.map((f) => <Badge key={f} tone={f === "oot_since" || f === "review_due" ? "danger" : "warn"}>{t(`${sys ? "sra" : "ra"}.flag.${f}` as StringKey)}</Badge>)}</>;
}

// ================================================================== plant list
export function RiskList({ kind = "instrument" }: { kind?: "instrument" | "system" }) {
  const sys = kind === "system";
  const base = sys ? "/qualification/risk" : "/calibration/risk";
  const { t, lang } = useI18n();
  const day = useDay();
  const every = useEvery();
  const toast = useToast();
  const [state, setState] = useState<"" | State>("");
  const [q, setQ] = useState("");
  const [busy, setBusy] = useState<string | null>(null);
  const list = useLoad(() => get<{ items: Row[]; counts: Record<State | "total", number>; can_author: boolean }>(`/api/risk?kind=${kind}&${state ? `state=${state}&` : ""}q=${encodeURIComponent(q)}`), [state, q, kind]);
  const assess = async (r: Row) => {
    setBusy(r.asset_id);
    try { const ra = await post<RA>(`/api/assets/${r.asset_id}/risk`, {}); navigate(`${base}/${ra.id}`); }
    catch (e) { toast(errorText(e, t)); setBusy(null); }
  };
  const c = list.data?.counts;
  return (
    <>
      <PageHead title={t(sys ? "sra.title" : "ra.title")} lead={t(sys ? "sra.lead" : "ra.lead")} />
      <div className="panel">
        {c && (
          <div className="cm-kpis" style={{ borderTop: 0, borderBottom: "1px solid var(--line)" }}>
            {(["approved", "review", "draft", "none"] as const).map((k) => (
              <button key={k} type="button" className={`cm-kpi cm-kpi-btn ${state === k ? "on" : ""}`} aria-pressed={state === k} onClick={() => setState(state === k ? "" : k)}>
                <strong className={k === "review" && c.review ? "text-danger" : ""}>{c[k]}</strong><span>{t(`ra.count.${k}` as StringKey)}</span>
              </button>
            ))}
          </div>
        )}
        <div className="toolbar">
          <input className="input" style={{ maxWidth: 280 }} placeholder={t("ra.search")} aria-label={t("ra.search")} value={q} onChange={(e) => setQ(e.target.value)} />
        </div>
        {list.error ? <LoadError error={list.error} onRetry={list.reload} /> : list.data && list.data.items.length === 0 ? (
          <Empty icon={<LuShieldCheck />} title={t(sys ? "sra.empty" : "ra.empty")} body={t(sys ? "sra.emptyBody" : "ra.emptyBody")} />
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead><tr><th>{t(sys ? "sra.col.system" : "ra.col.asset")}</th><th>{t("ra.col.crit")}</th><th className="num">{t("ra.col.rpn")}</th><th>{t("ra.col.interval")}</th>
                <th>{t("ra.col.review")}</th><th>{t("ra.col.state")}</th><th /></tr></thead>
              {!list.data ? <LoadingRows rows={6} cols={7} /> : (
                <tbody>
                  {list.data.items.map((r) => {
                    const crit = r.criticality ?? r.gmp_criticality;
                    return (
                      <tr key={r.asset_id}>
                        <td><Link to={`/assets/${r.asset_id}?tab=risk`} className="mono-id cell-main">{r.code}</Link>
                          <div className="small subtle">{lang === "ar" && r.name_ar ? r.name_ar : r.name_en} · {lang === "ar" && r.class_name_ar ? r.class_name_ar : r.class_name_en}</div></td>
                        <td><Badge tone={CRIT_TONE[crit]}>{t(`crit.${crit}` as StringKey)}</Badge></td>
                        <td className="num">{r.rpn ?? <span className="subtle">—</span>}</td>
                        <td className="small">{r.interval_value && r.interval_unit ? every(r.interval_value, r.interval_unit) : <span className="subtle">—</span>}
                          {r.flags.includes("interval_differs") && r.sch_value && r.sch_unit && <div className="small text-warn">{t("ra.schedule", { every: every(r.sch_value, r.sch_unit) })}</div>}</td>
                        <td className={`small nowrap ${r.flags.includes("review_due") ? "text-danger" : ""}`}>{r.review_due ? day(r.review_due) : "—"}</td>
                        <td><div className="row wrap" style={{ gap: 4 }}>
                          <Badge tone={STATE_TONE[r.state]} dot>{t(`ra.state.${r.state}` as StringKey)}</Badge>
                          <FlagBadges flags={r.flags} sys={sys} /></div></td>
                        <td className="nowrap" style={{ textAlign: "end" }}>
                          {r.draft_id ? <Link to={`${base}/${r.draft_id}`} className="btn btn-sm">{t("ra.openDraft", { v: r.draft_version ?? 1 })}</Link>
                            : r.id ? <Link to={`${base}/${r.id}`} className="btn btn-sm">{r.number} {t("ra.version", { v: r.version ?? 1 })}</Link>
                            : list.data!.can_author ? <Button size="sm" variant="primary" icon={<LuFilePlus2 />} busy={busy === r.asset_id} onClick={() => assess(r)}>{t("ra.assess")}</Button> : null}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              )}
            </table>
          </div>
        )}
      </div>
    </>
  );
}

// ================================================================== editor
function Score({ k, value, reason, edit, onValue, onReason, hint }: {
  k: "severity" | "occurrence" | "detectability"; value: number | null; reason: string; edit: boolean;
  onValue: (n: number) => void; onReason: (s: string) => void; hint?: ReactNode;
}) {
  const { t } = useI18n();
  return (
    <div className="cm-ra-score">
      <div className="cm-ra-score-head">
        <div><strong>{t(`ra.${k}` as StringKey)}</strong><div className="small muted">{t(`ra.${k}.q` as StringKey)}</div></div>
        <div className="seg cm-ra-seg" role="group" aria-label={t(`ra.${k}` as StringKey)}>
          {[1, 2, 3, 4, 5].map((n) => (
            <button key={n} type="button" disabled={!edit} aria-pressed={value === n} title={t(`ra.s.${k}.${n}` as StringKey)} onClick={() => onValue(n)}>{n}</button>
          ))}
        </div>
      </div>
      <div className={`small ${value ? "" : "subtle"}`}>{value ? t(`ra.s.${k}.${value}` as StringKey) : "—"}</div>
      {hint}
      {(edit || reason) && <textarea className="textarea" rows={2} aria-label={`${t(`ra.${k}` as StringKey)} – ${t("ra.reason")}`} placeholder={t("ra.reason")}
        value={reason} disabled={!edit} maxLength={2000} onChange={(e) => onReason(e.target.value)} />}
    </div>
  );
}

function blank(x: RA): Form {
  return Object.fromEntries(FORM_KEYS.map((k) => [k, k === "parameters" ? (x.parameters ?? []).map((p) => ({ ...p })) : x[k]])) as unknown as Form;
}

export function RiskPage({ id }: { id: string }) {
  const { t, lang, qty, dateTime } = useI18n();
  const { me } = useSession();
  const toast = useToast();
  const day = useDay();
  const every = useEvery();
  const { data: x, error, reload, setData } = useLoad(() => get<RA>(`/api/risk/${id}`), [id]);
  const [f, setF] = useState<Form | null>(null);
  const [dirty, setDirty] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [aiId, setAiId] = useState<string | null>(null);
  const [aiNotes, setAiNotes] = useState<string[]>([]);
  const [signing, setSigning] = useState(false);
  const [applyCrit, setApplyCrit] = useState(true);
  const [revising, setRevising] = useState(false);
  const [reviseReason, setReviseReason] = useState("");
  const [discarding, setDiscarding] = useState(false);
  useEffect(() => { if (x) { setF(blank(x)); setDirty(false); } }, [x]);
  const prop = useMemo(() => (f ? propose(f.use_area, f.severity, f.occurrence, f.detectability) : null), [f]);
  if (error) return <div className="panel"><LoadError error={error} onRetry={reload} /></div>;
  if (!x || !f) return <div className="panel"><div className="panel-body"><div className="skeleton" style={{ width: "40%" }} /></div></div>;
  if ((x as unknown as { kind?: string }).kind === "system") return <SystemRiskPage x={x as unknown as SRA} setData={(r) => setData(r as unknown as RA)} />;
  const edit = x.can_edit;
  const set = <K extends keyof Form>(k: K, v: Form[K]) => { setF({ ...f, [k]: v }); setDirty(true); };
  const differs: string[] = [];
  if (prop && f.criticality && f.criticality !== prop.criticality) differs.push("criticality");
  if (prop && f.interval_value && Math.abs((months(f.interval_value, f.interval_unit) ?? 0) - (months(prop.interval_value, prop.interval_unit) ?? 0)) > 0.01) differs.push("interval");
  const todo = x.status === "draft" ? missing(f, differs) : [];
  const rpn = f.severity && f.occurrence && f.detectability ? f.severity * f.occurrence * f.detectability : null;
  const a = x.asset;
  const save = async () => {
    setBusy("save"); setErr(null);
    try {
      const body: Record<string, unknown> = Object.fromEntries(FORM_KEYS.map((k) => [k, typeof f[k] === "string" ? ((f[k] as string).trim() || null) : f[k]]));
      body.parameters = f.parameters.filter((p) => p.parameter.trim());
      if (!f.interval_value || !f.interval_unit) { body.interval_value = null; body.interval_unit = null; }
      if (aiId) body.ai_suggestion_id = aiId;
      const out = await patch<RA>(`/api/risk/${x.id}`, body);
      setData(out); setAiId(null); toast(t("list.saved")); return out;
    } catch (e) { setErr(errorText(e, t)); throw e; } finally { setBusy(null); }
  };
  const aiDraft = async () => {
    setBusy("ai"); setErr(null);
    try {
      const r = await post<{ suggestion: { id: string }; fields: Partial<Form>; reviewer_notes: string[] }>(`/api/risk/${x.id}/ai-draft`);
      const next = { ...f };
      for (const k of FORM_KEYS) {
        const v = r.fields[k];
        if (v !== undefined && v !== null && !(Array.isArray(v) && !v.length)) (next as Record<string, unknown>)[k] = v;
      }
      setF(next); setAiId(r.suggestion.id); setAiNotes(r.reviewer_notes || []); setDirty(true);
      toast(t("ra.aiDone"));
    } catch (e) { setErr(errorText(e, t)); } finally { setBusy(null); }
  };
  const revise = async () => {
    setBusy("revise");
    try { const out = await post<RA>(`/api/assets/${x.asset_id}/risk`, { change_reason: reviseReason.trim() }); setRevising(false); navigate(`/calibration/risk/${out.id}`); }
    catch (e) { setErr(errorText(e, t)); } finally { setBusy(null); }
  };
  const setParam = (i: number, k: keyof Param, v: string) => set("parameters", f.parameters.map((p, j) => (j === i ? { ...p, [k]: v } : p)));
  const fromTemplate = () => {
    const rows: Record<string, Param> = {};
    for (const p of x.context.template_points) {
      const key = `${p.parameter}|${p.unit ?? ""}|${p.tolerance}`;
      rows[key] ??= { parameter: p.parameter, points: "", unit: p.unit, tolerance: p.tolerance, requirement: "", rationale: "" };
      rows[key].points = [rows[key].points, String(Number(p.nominal))].filter(Boolean).join(", ");
    }
    set("parameters", [...f.parameters, ...Object.values(rows)]);
  };
  const oot = x.context.history.slice(0, 3).filter((h) => h.verdict === "adjusted" || h.verdict === "fail").length;
  const sch = x.context.schedule;
  return (
    <>
      <Link to="/calibration/risk" className="back-link"><LuArrowLeft className="flip-rtl" aria-hidden /> {t("ra.title")}</Link>
      <div className="page-head">
        <div className="titles">
          <div className="row wrap" style={{ gap: 8 }}>
            <span className="mono-id cm-code">{x.number} · {t("ra.version", { v: x.version })}</span>
            <Badge tone={x.status === "approved" ? "ok" : x.status === "draft" ? "warn" : undefined} dot>{t(`ra.status.${x.status}` as StringKey)}</Badge>
            <FlagBadges flags={x.flags} />
          </div>
          <h1><Link to={`/assets/${a.id}?tab=risk`} className="mono-id">{a.code}</Link> · {nameOf(a, lang)}</h1>
          <p className="small muted">{a.class_name_en}{a.manufacturer && <> · {a.manufacturer} {a.model ?? ""}</>}{a.location_code && <> · {a.location_code}</>}
            {a.line_code && <> · {a.line_code}</>}{a.parent_code && <> · {t("assets.partOf", { code: a.parent_code })}</>} · {a.site_code}</p>
        </div>
        <div className="actions row wrap">
          {edit && me?.tenant?.ai.risk && <Button icon={<LuSparkles />} busy={busy === "ai"} onClick={aiDraft}>{busy === "ai" ? t("ra.aiBusy") : t("ra.aiDraft")}</Button>}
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
      {x.flags.includes("oot_since") && <Notice tone="danger">{t("ra.flag.oot_since")}: {x.oot_since.join(", ")}</Notice>}
      {x.change_reason && <p className="small muted">{t("ra.basedOn", { reason: x.change_reason })}</p>}
      {aiNotes.length > 0 && (
        <Notice tone="warn"><strong><LuSparkles aria-hidden /> {t("ra.aiNotes")}</strong>
          <ul className="cm-man-warn">{aiNotes.map((n, i) => <li key={i}>{n}</li>)}</ul></Notice>
      )}
      {x.can_approve || (edit && todo.length) ? (todo.length > 0 && (
        <Notice tone="warn"><strong>{t("ra.missing")}</strong><ul className="cm-man-warn">{todo.map((k) => <li key={k}>{t(`ra.miss.${k}` as StringKey)}</li>)}</ul></Notice>
      )) : null}

      <div className="cm-task-grid">
        <div className="stack">
          <section className="panel">
            <div className="panel-head"><h3>{t("ra.sec.use")}</h3></div>
            <div className="panel-body stack">
              <TA id="measures" label={t("ra.measures")} value={f.measures} edit={edit} rows={2} ai={!!aiId} onChange={(v) => set("measures", v)} />
              <div className="field">
                <label htmlFor="ra-use">{t("ra.use_area")}</label>
                <select id="ra-use" className="select" value={f.use_area ?? ""} disabled={!edit} onChange={(e) => set("use_area", (e.target.value || null) as Form["use_area"])}>
                  <option value="">—</option>
                  {USES.map((u) => <option key={u} value={u}>{t(`ra.use.${u}` as StringKey)}</option>)}
                </select>
              </div>
              <TA id="products" label={t("ra.products")} value={f.products} edit={edit} ai={!!aiId} onChange={(v) => set("products", v)} />
              <TA id="failure" label={t("ra.failure_effect")} value={f.failure_effect} edit={edit} ai={!!aiId} onChange={(v) => set("failure_effect", v)} />
              <TA id="controls" label={t("ra.controls")} value={f.controls} edit={edit} rows={2} ai={!!aiId} onChange={(v) => set("controls", v)} />
            </div>
          </section>

          <section className="panel">
            <div className="panel-head"><h3>{t("ra.sec.scores")}</h3></div>
            <div className="panel-body stack">
              <Score k="severity" value={f.severity} reason={f.severity_reason ?? ""} edit={edit} onValue={(n) => set("severity", n)} onReason={(s) => set("severity_reason", s)} />
              <Score k="occurrence" value={f.occurrence} reason={f.occurrence_reason ?? ""} edit={edit} onValue={(n) => set("occurrence", n)} onReason={(s) => set("occurrence_reason", s)}
                hint={x.context.occurrence_hint ? <div className={`small ${(f.occurrence ?? 0) < x.context.occurrence_hint ? "text-danger" : "muted"}`}>
                  <LuTriangleAlert aria-hidden /> {t("ra.hint", { n: oot, min: x.context.occurrence_hint })}</div> : null} />
              <Score k="detectability" value={f.detectability} reason={f.detectability_reason ?? ""} edit={edit} onValue={(n) => set("detectability", n)} onReason={(s) => set("detectability_reason", s)} />
              <div className="cm-ra-result">
                <div className="cm-ra-rpn"><span className="small muted">{t("ra.rpn")}</span><strong>{rpn ?? "—"}</strong>
                  {rpn && <span className="small subtle">{t("ra.rpnFormula", { s: f.severity!, o: f.occurrence!, d: f.detectability! })}</span>}</div>
                <div className="cm-ra-prop">
                  <span className="small muted">{t("ra.proposal")}</span>
                  {prop ? <div className="row wrap" style={{ gap: 8 }}>
                    <Badge tone={CRIT_TONE[prop.criticality]}>{t(`crit.${prop.criticality}` as StringKey)}</Badge>
                    <strong>{every(prop.interval_value, prop.interval_unit)}</strong>
                    {edit && differs.length > 0 && <Button size="sm" onClick={() => { setF({ ...f, criticality: prop.criticality, interval_value: prop.interval_value, interval_unit: prop.interval_unit }); setDirty(true); }}>{t("ra.useProposal")}</Button>}
                  </div> : <span className="small subtle">{t("ra.proposalNone")}</span>}
                </div>
              </div>
              <p className="small subtle">{t("ra.rules")}</p>
            </div>
          </section>

          <section className="panel">
            <div className="panel-head"><h3>{t("ra.sec.conclusion")}</h3></div>
            <div className="panel-body stack">
              <div className="field">
                <span className="field-label">{t("ra.criticality")}</span>
                <div className="seg" role="group" aria-label={t("ra.criticality")}>
                  {CRITS.map((c) => <button key={c} type="button" disabled={!edit} aria-pressed={f.criticality === c} onClick={() => set("criticality", c)}>{t(`crit.${c}` as StringKey)}</button>)}
                </div>
              </div>
              <div className="grid-2">
                <div className="field">
                  <label htmlFor="ra-iv">{t("ra.interval")}</label>
                  <div className="row" style={{ gap: 6 }}>
                    <input id="ra-iv" className="input" type="number" min={1} max={3650} style={{ maxWidth: 100 }} value={f.interval_value ?? ""} disabled={!edit}
                      onChange={(e) => { const n = e.target.value ? Number(e.target.value) : null; setF({ ...f, interval_value: n, interval_unit: n ? (f.interval_unit ?? "month") : null }); setDirty(true); }} />
                    <select className="select" aria-label={t("ra.interval")} value={f.interval_unit ?? "month"} disabled={!edit}
                      onChange={(e) => set("interval_unit", e.target.value as Unit)}>
                      {(["day", "week", "month", "year"] as const).map((u) => <option key={u} value={u}>{t(`unit.${u}` as StringKey)}</option>)}
                    </select>
                  </div>
                  {sch && <div className="small muted">{t("ra.schedule", { every: every(sch.interval_value, sch.interval_unit) })}</div>}
                </div>
                <div className="field">
                  <label htmlFor="ra-rv">{t("ra.review_months")}</label>
                  <input id="ra-rv" className="input" type="number" min={6} max={120} style={{ maxWidth: 100 }} value={f.review_months} disabled={!edit}
                    onChange={(e) => set("review_months", Number(e.target.value) || 36)} />
                  {x.review_due && <div className="small muted">{day(x.review_due)}</div>}
                </div>
              </div>
              {edit && differs.length > 0 && <Notice tone="warn">{t("ra.rationaleNeeded", { what: differs.map((d) => t(`ra.differs.${d}` as StringKey)).join(", ") })}</Notice>}
              <TA id="rationale" label={t("ra.rationale")} value={f.rationale} edit={edit} ai={!!aiId} onChange={(v) => set("rationale", v)} />
            </div>
          </section>

          <section className="panel">
            <div className="panel-head"><h3>{t("ra.sec.params")}</h3><span className="spacer" />
              {edit && x.context.template_points.length > 0 && <Button size="sm" icon={<LuCopy />} onClick={fromTemplate}>{t("ra.fromTemplate")}</Button>}
              {edit && <Button size="sm" icon={<LuPlus />} onClick={() => set("parameters", [...f.parameters, { parameter: "", points: "", unit: "", tolerance: "", requirement: "", rationale: "" }])}>{t("ra.addParam")}</Button>}
            </div>
            {f.parameters.length === 0 ? <div className="panel-body small subtle">{t("ra.noParams")}</div> : (
              <div className="table-wrap">
                <table className="table cm-ra-params">
                  <thead><tr><th>{t("ra.p.parameter")}</th><th>{t("ra.p.points")}</th><th>{t("ra.p.unit")}</th><th>{t("ra.p.tolerance")}</th>
                    <th>{t("ra.p.requirement")}</th><th>{t("ra.p.rationale")}</th>{edit && <th />}</tr></thead>
                  <tbody>
                    {f.parameters.map((p, i) => (
                      <tr key={i}>
                        {(["parameter", "points", "unit", "tolerance", "requirement", "rationale"] as const).map((k) => (
                          <td key={k}>{edit ? (k === "requirement" || k === "rationale"
                            ? <textarea className="textarea" rows={2} aria-label={t(`ra.p.${k}` as StringKey)} value={p[k] ?? ""} maxLength={1000} onChange={(e) => setParam(i, k, e.target.value)} />
                            : <input className="input" aria-label={t(`ra.p.${k}` as StringKey)} value={p[k] ?? ""} maxLength={k === "parameter" ? 200 : k === "points" ? 500 : 200} onChange={(e) => setParam(i, k, e.target.value)} />)
                            : <span className="small">{p[k] || "—"}</span>}</td>
                        ))}
                        {edit && <td><Button size="sm" variant="ghost" iconOnly icon={<LuTrash2 />} aria-label={t("ra.removeParam")} onClick={() => set("parameters", f.parameters.filter((_, j) => j !== i))} /></td>}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>
          {x.ai && <p className="small subtle"><LuSparkles aria-hidden /> {x.ai.model}{x.ai.reviewed_by_name ? ` · ${x.ai.reviewed_by_name}` : ""}
            {x.ai.changed_fields && Object.keys(x.ai.changed_fields).length ? ` · ${t("asset.ai.changed", { fields: Object.keys(x.ai.changed_fields).join(", ") })}` : ""}</p>}
          {x.created_by_name && <p className="small subtle">{t("ra.by", { name: x.created_by_name })}</p>}
        </div>

        <aside className="stack">
          <section className="panel">
            <div className="panel-head"><h3>{t("ra.side.instrument")}</h3></div>
            <dl className="facts panel-body" style={{ margin: 0 }}>
              <div><dt>{t("af.gmp_criticality")}</dt><dd><Badge tone={CRIT_TONE[a.gmp_criticality]}>{t(`crit.${a.gmp_criticality}` as StringKey)}</Badge></dd></div>
              <div><dt>{t("ra.side.schedule")}</dt><dd>{sch ? every(sch.interval_value, sch.interval_unit) : t("ra.notScheduled")}</dd></div>
              {(a.range_min !== null || a.range_max !== null) && <div><dt>{t("ra.range")}</dt><dd className="small">{a.range_min ?? ""} – {a.range_max ?? ""} {a.unit ?? ""}</dd></div>}
              {a.resolution && <div><dt>{t("af.resolution")}</dt><dd className="small">{a.resolution}</dd></div>}
            </dl>
          </section>
          <section className="panel">
            <div className="panel-head"><h3>{t("ra.side.template")}</h3>{sch?.template_code && <span className="small subtle mono-id">{sch.template_code} v{sch.template_version}</span>}</div>
            {x.context.template_points.length === 0 ? <div className="panel-body small subtle">{t("ra.side.noTemplate")}</div> : (
              <div className="table-wrap"><table className="table">
                <tbody>{x.context.template_points.map((p) => (
                  <tr key={p.seq}><td className="small">{p.parameter}</td><td className="num small nowrap">{qty(p.nominal, 6)} {p.unit ?? ""}</td><td className="small nowrap">{p.tolerance}</td></tr>
                ))}</tbody>
              </table></div>
            )}
          </section>
          <section className="panel">
            <div className="panel-head"><h3>{t("ra.side.history")}</h3></div>
            {x.context.history.length === 0 ? <div className="panel-body small subtle">{t("ra.side.noHistory")}</div> : (
              <ul className="plain-list panel-body small" style={{ margin: 0 }}>
                {x.context.history.map((h) => (
                  <li key={h.id} className="row" style={{ gap: 8, justifyContent: "space-between" }}>
                    <Link to={`/calibration/tasks/${h.id}`} className="mono-id">{h.number}</Link><span className="subtle">{day(h.performed_date)}</span><VerdictBadge verdict={h.verdict} />
                  </li>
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
                    {v.id === x.id ? <strong>{t("ra.version", { v: v.version })}</strong> : <Link to={`/calibration/risk/${v.id}`}>{t("ra.version", { v: v.version })}</Link>}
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
            setData(await post<RA>(`/api/risk/${x.id}/approve`, { ...v, reason: v.reason || null, apply_criticality: applyCrit }));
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
            navigate(prev ? `/calibration/risk/${prev.id}` : `/assets/${r.asset_id}?tab=risk`);
          }} />
      )}
    </>
  );
}

function TA({ id, label, value, edit, onChange, rows = 3, ai }: { id: string; label: string; value: string | null; edit: boolean; onChange: (v: string) => void; rows?: number; ai?: boolean }) {
  return (
    <div className="field">
      <label htmlFor={`ra-${id}`}>{label}</label>
      <textarea id={`ra-${id}`} className={`textarea ${ai ? "ai-filled" : ""}`} rows={rows} value={value ?? ""} disabled={!edit} maxLength={8000} onChange={(e) => onChange(e.target.value)} />
    </div>
  );
}

// ================================================================== asset tab
export function AssetRisk({ assetId }: { assetId: string }) {
  const { t } = useI18n();
  const toast = useToast();
  const day = useDay();
  const every = useEvery();
  const [busy, setBusy] = useState(false);
  const { data, error, reload } = useLoad(() => get<{ current: (RA & { rpn: number | null }) | null; draft: { id: string; version: number } | null;
    flags: Flag[]; can_create: boolean; kind?: "instrument" | "system"; versions: { id: string; version: number; status: RA["status"]; approved_at: string | null }[] }>(`/api/assets/${assetId}/risk`), [assetId]);
  if (error) return <div className="panel"><LoadError error={error} onRetry={reload} /></div>;
  if (!data) return <div className="panel"><div className="panel-body"><div className="skeleton" style={{ width: "40%" }} /></div></div>;
  const start = async () => {
    setBusy(true);
    try { const ra = await post<RA>(`/api/assets/${assetId}/risk`, {}); navigate(`${data?.kind === "system" ? "/qualification/risk" : "/calibration/risk"}/${ra.id}`); }
    catch (e) { toast(errorText(e, t)); setBusy(false); }
  };
  const c = data.current;
  return (
    <section className="panel">
      <div className="panel-head"><h3>{t("ra.assetTab")}</h3><span className="spacer" />
        {data.draft ? <Link to={`${data?.kind === "system" ? "/qualification/risk" : "/calibration/risk"}/${data.draft.id}`} className="btn btn-sm">{t("ra.openDraft", { v: data.draft.version })}</Link>
          : !c && data.can_create ? <Button size="sm" variant="primary" icon={<LuFilePlus2 />} busy={busy} onClick={start}>{t("ra.assess")}</Button> : null}
      </div>
      <div className="panel-body stack">
        {!c && !data.draft && <p className="muted">{t("ra.assetNone")}</p>}
        {data.draft && <Notice tone="warn">{t("ra.assetDraftOpen", { v: data.draft.version })}</Notice>}
        {c && (
          <>
            <div className="row wrap" style={{ gap: 8 }}>
              <Link to={`${data?.kind === "system" ? "/qualification/risk" : "/calibration/risk"}/${c.id}`} className="mono-id cell-main">{t("ra.assetCurrent", { number: c.number, v: c.version })}</Link>
              <FlagBadges flags={data.flags} sys={data.kind === "system"} />
            </div>
            <dl className="facts" style={{ margin: 0 }}>
              <div><dt>{t("ra.criticality")}</dt><dd>{c.criticality ? <Badge tone={CRIT_TONE[c.criticality]}>{t(`crit.${c.criticality}` as StringKey)}</Badge> : "—"}</dd></div>
              <div><dt>{t("ra.rpn")}</dt><dd>{c.rpn ?? "—"} <span className="small subtle">({c.severity} × {c.occurrence} × {c.detectability})</span></dd></div>
              <div><dt>{t("ra.interval")}</dt><dd>{c.interval_value && c.interval_unit ? every(c.interval_value, c.interval_unit) : "—"}</dd></div>
              <div><dt>{t("ra.col.review")}</dt><dd className={data.flags.includes("review_due") ? "text-danger" : ""}>{c.review_due ? day(c.review_due) : "—"}</dd></div>
            </dl>
          </>
        )}
      </div>
    </section>
  );
}

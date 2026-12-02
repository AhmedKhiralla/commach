// Breakdown work orders: anyone reports; engineering repairs and signs; a second person verifies and returns the
// equipment to service under signature.
import { useEffect, useMemo, useState } from "react";
import { LuArrowLeft, LuCircleCheck, LuPlay, LuPrinter, LuRotateCcw, LuSave, LuSignature, LuSiren, LuTriangleAlert, LuX } from "react-icons/lu";
import { Badge, Button, Dialog, Empty, LoadError, LoadingRows, Notice, PageHead, SelectField, Switch, TextField, errorText, useLoad, useToast } from "../components/ui";
import { SignDialog } from "../components/work";
import { get, patch, post } from "../lib/api";
import { useI18n } from "../lib/i18n";
import { Link, navigate } from "../lib/router";
import { useSession } from "../lib/session";
import type { StringKey } from "../lib/strings";
import { PmParts, type Part } from "./PmChecklist";

type Status = "reported" | "in_progress" | "completed" | "closed" | "cancelled";
type Prio = "urgent" | "high" | "normal" | "low";
const CATS = ["mechanical", "electrical", "pneumatic", "hydraulic", "instrument", "software", "utility", "operation", "wear", "other"] as const;
const ST_TONE: Record<Status, "danger" | "warn" | "brand" | "ok" | undefined> = { reported: "danger", in_progress: "warn", completed: "brand", closed: "ok", cancelled: undefined };
const PRIO_TONE: Record<Prio, "danger" | "warn" | undefined> = { urgent: "danger", high: "warn", normal: undefined, low: undefined };

interface WoRow {
  id: string; number: string; status: Status; priority: Prio; symptom: string; machine_down: boolean; reported_at: string; reported_by_name: string | null;
  asset_id: string; asset_code: string; asset_name_en: string; asset_name_ar: string | null; asset_status: string; site_code: string; location_code: string | null;
  failure_category: string | null; assigned_name: string | null; downtime_h: number | null; finished_at: string | null;
}
interface Wo extends WoRow {
  site_id: string; batch_ref: string | null; started_at: string | null; started_by_name: string | null; took_out_of_service: boolean;
  cause: string | null; action_taken: string | null; performer: "internal" | "external"; vendor_id: string | null; vendor_name: string | null;
  labour_hours: number | null; gmp_impact: boolean; gmp_impact_note: string | null; recal_needed: boolean; requal_needed: boolean; post_checks: string | null;
  assigned_user_id: string | null; completed_by_name: string | null; completed_at: string | null; verified_at: string | null; verified_by_name: string | null;
  verify_note: string | null; returned_to_service: boolean; cancel_reason: string | null; repair_h: number | null; source: string;
  parts: { spare_part_id: string | null; name: string; part_no: string | null; qty: number; unit: string | null; notes: string | null; part_code: string | null }[];
  issued: Record<string, number>; signatures: { id: number; meaning: string; statement: string; user_name: string; signed_at: string; record_hash: string }[];
  deviation: { id: string; number: string; status: string } | null; history: { id: string; number: string; status: Status; reported_at: string; failure_category: string | null; symptom: string }[];
  gate: string[]; technicians: { id: string; full_name: string }[];
  can_start: boolean; can_edit: boolean; can_complete: boolean; can_verify: boolean; can_send_back: boolean; can_cancel: boolean; can_sign_out: boolean;
  deviation_created?: { number: string } | null;
}
interface Kpi { open: number; to_verify: number; down_now: number; year: number; downtime_h: number; mttr_h: number | null; by_category: Record<string, number> }

export function Breakdowns() {
  const { t, lang, dateTime } = useI18n();
  const [state, setState] = useState<"open" | "to_verify" | "closed" | "">("open");
  const [q, setQ] = useState("");
  const d = useLoad(() => get<{ items: WoRow[]; kpi: Kpi }>(`/api/work-orders?${state ? `state=${state}&` : ""}q=${encodeURIComponent(q)}`), [state, q]);
  const pre = new URLSearchParams(window.location.search).get("report");
  const [reporting, setReporting] = useState<string | null>(pre);
  const k = d.data?.kpi;
  const top = k ? Object.entries(k.by_category).sort((a, b) => b[1] - a[1]).slice(0, 3) : [];
  return (
    <>
      <PageHead title={t("wo.title")} lead={t("wo.lead")} actions={<Button variant="primary" icon={<LuSiren />} onClick={() => setReporting("")}>{t("wo.report")}</Button>} />
      <div className="panel">
        {k && (
          <div className="cm-kpis" style={{ borderTop: 0, borderBottom: "1px solid var(--line)" }}>
            <button type="button" className={`cm-kpi cm-kpi-btn ${state === "open" ? "on" : ""}`} onClick={() => setState("open")}><strong className={k.open ? "text-danger" : undefined}>{k.open}</strong><span>{t("wo.k.open")}</span>
              {k.down_now > 0 && <span className="small text-danger">{t("wo.k.down", { n: k.down_now })}</span>}</button>
            <button type="button" className={`cm-kpi cm-kpi-btn ${state === "to_verify" ? "on" : ""}`} onClick={() => setState("to_verify")}><strong>{k.to_verify}</strong><span>{t("wo.k.verify")}</span></button>
            <button type="button" className={`cm-kpi cm-kpi-btn ${state === "closed" ? "on" : ""}`} onClick={() => setState("closed")}><strong>{k.year}</strong><span>{t("wo.k.year")}</span></button>
            <div className="cm-kpi"><strong>{k.downtime_h}</strong><span>{t("wo.k.downtime")}</span></div>
            <div className="cm-kpi"><strong>{k.mttr_h ?? "—"}</strong><span>{t("wo.k.mttr")}</span>
              {top.length > 0 && <span className="small subtle">{top.map(([c, n]) => `${t(`wo.cat.${c}` as StringKey)} ${n}`).join(" · ")}</span>}</div>
          </div>
        )}
        <div className="toolbar">
          <div className="seg" role="group">
            {(["open", "to_verify", "closed", ""] as const).map((s) => <button key={s || "all"} type="button" aria-pressed={state === s} onClick={() => setState(s)}>{t(`wo.f.${s || "all"}` as StringKey)}</button>)}
          </div>
          <input className="input" type="search" style={{ maxWidth: 260 }} placeholder={t("wo.search")} aria-label={t("wo.search")} value={q} onChange={(e) => setQ(e.target.value)} />
        </div>
        {d.error ? <LoadError error={d.error} onRetry={d.reload} /> : !d.data ? <LoadingRows rows={5} cols={6} /> : d.data.items.length === 0 ? (
          <Empty icon={<LuCircleCheck />} title={t(state === "open" ? "wo.emptyOpen" : "wo.empty")} body={t("wo.emptyBody")} />
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead><tr><th>{t("wo.col.number")}</th><th>{t("wo.col.asset")}</th><th>{t("wo.col.symptom")}</th><th>{t("wo.col.status")}</th><th>{t("wo.col.reported")}</th><th className="num">{t("wo.col.downtime")}</th></tr></thead>
              <tbody>
                {d.data.items.map((w) => (
                  <tr key={w.id} className="row-link" onClick={() => navigate(`/maintenance/breakdowns/${w.id}`)}>
                    <td><Link to={`/maintenance/breakdowns/${w.id}`} className="mono-id" onClick={(e) => e.stopPropagation()}>{w.number}</Link>
                      {w.priority !== "normal" && <div><Badge tone={PRIO_TONE[w.priority]}>{t(`wo.prio.${w.priority}` as StringKey)}</Badge></div>}</td>
                    <td><span className="mono-id">{w.asset_code}</span><div className="small subtle">{lang === "ar" && w.asset_name_ar ? w.asset_name_ar : w.asset_name_en}</div></td>
                    <td className="small" style={{ maxWidth: 360 }}>{w.symptom}{w.machine_down && w.status !== "closed" && w.status !== "cancelled" && <div className="text-danger"><LuTriangleAlert aria-hidden /> {t("wo.down")}</div>}</td>
                    <td><Badge tone={ST_TONE[w.status]} dot>{t(`wo.st.${w.status}` as StringKey)}</Badge>{w.assigned_name && <div className="small subtle">{w.assigned_name}</div>}</td>
                    <td className="small nowrap">{dateTime(w.reported_at)}<div className="subtle">{w.reported_by_name}</div></td>
                    <td className="num small">{w.downtime_h != null ? `${w.downtime_h} h` : "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
      {reporting !== null && <ReportDialog assetId={reporting || undefined} onClose={() => { setReporting(null); if (pre) navigate("/maintenance/breakdowns", true); }}
        onDone={(w) => navigate(`/maintenance/breakdowns/${w.id}`)} />}
    </>
  );
}

interface AssetHit { id: string; code: string; name_en: string; name_ar: string | null; status: string; location_code: string | null }

export function ReportDialog({ assetId, onClose, onDone }: { assetId?: string; onClose: () => void; onDone: (w: Wo) => void }) {
  const { t, lang } = useI18n();
  const [q, setQ] = useState("");
  const [hits, setHits] = useState<AssetHit[]>([]);
  const [asset, setAsset] = useState<AssetHit | null>(null);
  const [symptom, setSymptom] = useState("");
  const [prio, setPrio] = useState<Prio>("normal");
  const [down, setDown] = useState(true);
  const [batch, setBatch] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    if (assetId) get<AssetHit & Record<string, unknown>>(`/api/assets/${assetId}`).then((a) => setAsset({ id: a.id, code: a.code, name_en: a.name_en, name_ar: a.name_ar,
      status: a.status, location_code: (a.location_code as string) ?? null })).catch(() => {});
  }, [assetId]);
  useEffect(() => {
    if (q.trim().length < 2) { setHits([]); return; }
    const h = setTimeout(() => get<{ items: AssetHit[] }>(`/api/assets?q=${encodeURIComponent(q.trim())}&limit=12`).then((r) => setHits(r.items.slice(0, 12))).catch(() => {}), 200);
    return () => clearTimeout(h);
  }, [q]);
  const send = async () => {
    if (!asset) return;
    setBusy(true); setErr(null);
    try { onDone(await post<Wo>("/api/work-orders", { asset_id: asset.id, symptom: symptom.trim(), priority: prio, machine_down: down, batch_ref: batch.trim() || null })); }
    catch (e) { setErr(errorText(e, t)); setBusy(false); }
  };
  return (
    <Dialog title={t("wo.report")} onClose={onClose} footer={<>
      <Button onClick={onClose}>{t("common.cancel")}</Button>
      <Button variant="primary" busy={busy} disabled={!asset || symptom.trim().length < 3} onClick={send}>{t("wo.send")}</Button></>}>
      {err && <Notice tone="danger">{err}</Notice>}
      <div className="field">
        <label htmlFor="wo-asset">{t("wo.equipment")}</label>
        {asset ? <div className="row" style={{ gap: 8 }}><span className="mono-id">{asset.code}</span><span className="grow">{lang === "ar" && asset.name_ar ? asset.name_ar : asset.name_en}</span>
          {!assetId && <Button size="sm" variant="ghost" iconOnly icon={<LuX />} aria-label={t("wo.changeAsset")} onClick={() => setAsset(null)} />}</div> : <>
          <input id="wo-asset" className="input" type="search" autoFocus placeholder={t("wo.findAsset")} value={q} onChange={(e) => setQ(e.target.value)} />
          {hits.length > 0 && <ul className="plain-list cm-wo-hits">{hits.map((h) => (
            <li key={h.id}><button type="button" onClick={() => setAsset(h)}><span className="mono-id">{h.code}</span> {lang === "ar" && h.name_ar ? h.name_ar : h.name_en}
              {h.location_code && <span className="subtle"> · {h.location_code}</span>}</button></li>))}</ul>}
        </>}
      </div>
      <div className="field"><label htmlFor="wo-sym">{t("wo.symptom")}</label>
        <textarea id="wo-sym" className="textarea" rows={3} maxLength={2000} placeholder={t("wo.symptomHint")} value={symptom} onChange={(e) => setSymptom(e.target.value)} /></div>
      <div className="field"><span className="field-label">{t("wo.priority")}</span>
        <div className="seg" role="group">{(["urgent", "high", "normal", "low"] as const).map((p) => <button key={p} type="button" aria-pressed={prio === p} onClick={() => setPrio(p)}>{t(`wo.prio.${p}` as StringKey)}</button>)}</div></div>
      <label className="row small" style={{ gap: 8 }}><Switch checked={down} onChange={setDown} label={t("wo.machineDown")} /> {t("wo.machineDown")}</label>
      <TextField label={t("wo.batch")} value={batch} onChange={setBatch} maxLength={120} />
    </Dialog>
  );
}

const toPart = (p: Wo["parts"][number]): Part => ({ name: p.name, part_no: p.part_no ?? "", qty: String(p.qty), unit: p.unit ?? "", notes: p.notes ?? "", spare_part_id: p.spare_part_id });
const local = (iso: string | null) => (iso ? new Date(new Date(iso).getTime() - new Date().getTimezoneOffset() * 60000).toISOString().slice(0, 16) : "");

export function WorkOrderPage({ id }: { id: string }) {
  const { t, lang, dateTime } = useI18n();
  const toast = useToast();
  const { me } = useSession();
  const d = useLoad(() => get<Wo>(`/api/work-orders/${id}`), [id]);
  const vendors = useLoad(() => get<{ items: { id: string; code: string; name: string }[] }>("/api/vendors"), []);
  const [f, setF] = useState<Record<string, unknown>>({});
  const [parts, setParts] = useState<Part[]>([]);
  const [dirty, setDirty] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [dlg, setDlg] = useState<null | "start" | "complete" | "verify" | "send_back" | "cancel">(null);
  const [out, setOut] = useState(true);
  const [ret, setRet] = useState(true);
  const [note, setNote] = useState("");
  const w = d.data;
  useEffect(() => {
    if (!w) return;
    setF({ failure_category: w.failure_category ?? "", cause: w.cause ?? "", action_taken: w.action_taken ?? "", performer: w.performer, vendor_id: w.vendor_id ?? "",
      labour_hours: w.labour_hours ?? "", finished_at: local(w.finished_at), gmp_impact: w.gmp_impact, gmp_impact_note: w.gmp_impact_note ?? "",
      recal_needed: w.recal_needed, requal_needed: w.requal_needed, post_checks: w.post_checks ?? "", assigned_user_id: w.assigned_user_id ?? "", priority: w.priority });
    setParts(w.parts.map(toPart)); setDirty(false);
  }, [w]);
  const set = (k: string, v: unknown) => { setF((x) => ({ ...x, [k]: v })); setDirty(true); };
  const body = useMemo(() => ({
    failure_category: f.failure_category || null, cause: String(f.cause ?? "").trim() || null, action_taken: String(f.action_taken ?? "").trim() || null,
    performer: f.performer, vendor_id: f.performer === "external" ? f.vendor_id || null : null, labour_hours: f.labour_hours === "" ? null : Number(f.labour_hours),
    finished_at: f.finished_at ? new Date(String(f.finished_at)).toISOString() : null, gmp_impact: !!f.gmp_impact, gmp_impact_note: String(f.gmp_impact_note ?? "").trim() || null,
    recal_needed: !!f.recal_needed, requal_needed: !!f.requal_needed, post_checks: String(f.post_checks ?? "").trim() || null,
    assigned_user_id: f.assigned_user_id || null, priority: f.priority,
    parts: parts.filter((p) => p.name.trim()).map((p) => ({ spare_part_id: p.spare_part_id || null, name: p.name.trim(), part_no: p.part_no || null, qty: Number(p.qty) || 1, unit: p.unit || null, notes: p.notes || null })),
  }), [f, parts]);
  if (d.error) return <div className="panel"><LoadError error={d.error} onRetry={d.reload} /></div>;
  if (!w) return <div className="panel"><div className="panel-body"><div className="skeleton" style={{ width: "40%" }} /></div></div>;
  const save = async (quiet = false) => {
    setBusy(true); setErr(null);
    try { const x = await patch<Wo>(`/api/work-orders/${w.id}`, body); d.setData(x); if (!quiet) toast(t("list.saved")); }
    catch (e) { setErr(errorText(e, t)); throw e; } finally { setBusy(false); }
  };
  const act = async (path: string, payload: unknown, msg: string) => {
    const x = await post<Wo>(`/api/work-orders/${w.id}/${path}`, payload); d.setData(x); setDlg(null); toast(msg);
    if (x.deviation_created) toast(t("wo.devOpened", { n: x.deviation_created.number }));
  };
  const edit = w.can_edit;
  const name = lang === "ar" && w.asset_name_ar ? w.asset_name_ar : w.asset_name_en;
  const canOut = w.machine_down && w.can_sign_out && !["out_of_service", "quarantined"].includes(w.asset_status);
  const meIsCompleter = w.signatures.some((s) => s.meaning === "breakdown_completed" && s.user_name === me?.user.full_name);
  const ta = (k: string, label: string, rows = 3) => (
    <div className="field"><label htmlFor={`wo-${k}`}>{label}</label>
      <textarea id={`wo-${k}`} className="textarea" rows={rows} maxLength={4000} disabled={!edit} value={String(f[k] ?? "")} onChange={(e) => set(k, e.target.value)} /></div>);
  return (
    <>
      <Link to="/maintenance/breakdowns" className="back-link"><LuArrowLeft className="flip-rtl" aria-hidden /> {t("wo.title")}</Link>
      <div className="page-head">
        <div className="titles">
          <div className="row wrap" style={{ gap: 8 }}>
            <span className="mono-id cm-code">{w.number}</span>
            <Badge tone={ST_TONE[w.status]} dot>{t(`wo.st.${w.status}` as StringKey)}</Badge>
            <Badge tone={PRIO_TONE[w.priority]}>{t(`wo.prio.${w.priority}` as StringKey)}</Badge>
            {w.machine_down && !["closed", "cancelled"].includes(w.status) && <Badge tone="danger">{t("wo.down")}</Badge>}
          </div>
          <h1><Link to={`/assets/${w.asset_id}?tab=maintenance`} className="mono-id">{w.asset_code}</Link> · {name}</h1>
          <p className="small muted">{w.location_code && <>{w.location_code} · </>}{w.site_code} · {t(`status.${w.asset_status}` as StringKey)}</p>
        </div>
        <div className="actions row wrap">
          {w.can_start && <Button variant="primary" icon={<LuPlay />} onClick={() => setDlg("start")}>{t("wo.start")}</Button>}
          {edit && <Button icon={<LuSave />} busy={busy} disabled={!dirty} onClick={() => save().catch(() => {})}>{t("common.save")}</Button>}
          {w.can_complete && <Button variant="primary" icon={<LuSignature />} onClick={() => setDlg("complete")}>{t("wo.complete")}</Button>}
          {w.can_verify && <Button variant="primary" icon={<LuCircleCheck />} disabled={meIsCompleter} title={meIsCompleter ? t("wo.fourEyes") : undefined} onClick={() => setDlg("verify")}>{t("wo.verify")}</Button>}
          {w.can_send_back && <Button icon={<LuRotateCcw />} onClick={() => setDlg("send_back")}>{t("wo.sendBack")}</Button>}
          <Button icon={<LuPrinter />} onClick={() => window.open(`/api/work-orders/${w.id}/pdf`, "_blank", "noopener")}>{t("ra.print")}</Button>
          {w.can_cancel && <Button variant="ghost" icon={<LuX />} onClick={() => setDlg("cancel")}>{t("wo.cancel")}</Button>}
        </div>
      </div>
      {err && <Notice tone="danger">{err}</Notice>}
      {w.status === "completed" && w.gate.length > 0 && <Notice tone="warn">{t("wo.gateNote", { what: w.gate.map((g) => t(`wo.gate.${g}` as StringKey)).join(", ") })}</Notice>}
      {w.deviation && <Notice tone="warn">{t("wo.devLine")} <Link to={`/deviations/${w.deviation.id}`} className="mono-id">{w.deviation.number}</Link> ({t(`dev.status.${w.deviation.status}` as StringKey)})</Notice>}
      {w.status === "cancelled" && <Notice>{t("wo.cancelled", { reason: w.cancel_reason ?? "" })}</Notice>}

      <div className="cm-task-grid">
        <div className="stack">
          <section className="panel">
            <div className="panel-head"><h3>{t("wo.sec.report")}</h3></div>
            <div className="panel-body stack" style={{ gap: 6 }}>
              <p style={{ margin: 0 }}>{w.symptom}</p>
              <p className="small muted" style={{ margin: 0 }}>{t("wo.reportedBy", { name: w.reported_by_name ?? "—", at: dateTime(w.reported_at) })}
                {" · "}{w.machine_down ? t("wo.down") : t("wo.running")}{w.batch_ref && <> · {t("wo.batch")}: {w.batch_ref}</>}</p>
            </div>
          </section>
          {w.status !== "reported" && w.status !== "cancelled" && (
            <section className="panel">
              <div className="panel-head"><h3>{t("wo.sec.repair")}</h3>
                <span className="small muted">{w.started_at && t("wo.startedBy", { name: w.started_by_name ?? "", at: dateTime(w.started_at) })}{w.took_out_of_service && <> · {t("wo.tookOut")}</>}</span></div>
              <div className="panel-body stack">
                <div className="grid-2">
                  <SelectField label={t("wo.assignee")} value={String(f.assigned_user_id ?? "")} disabled={!edit} onChange={(v) => set("assigned_user_id", v)}
                    options={[{ value: "", label: "—" }, ...w.technicians.map((u) => ({ value: u.id, label: u.full_name }))]} />
                  <SelectField label={t("wo.category")} value={String(f.failure_category ?? "")} disabled={!edit} onChange={(v) => set("failure_category", v)}
                    options={[{ value: "", label: "—" }, ...CATS.map((c) => ({ value: c, label: t(`wo.cat.${c}` as StringKey) }))]} />
                </div>
                {ta("cause", t("wo.cause"))}
                {ta("action_taken", t("wo.action"))}
                <div className="grid-2">
                  <div className="field"><span className="field-label">{t("wo.by")}</span>
                    <div className="seg" role="group">{(["internal", "external"] as const).map((p) => <button key={p} type="button" disabled={!edit} aria-pressed={f.performer === p} onClick={() => set("performer", p)}>{t(p === "internal" ? "qt.inhouse" : "qt.contractor")}</button>)}</div></div>
                  {f.performer === "external" ? <SelectField label={t("qt.contractorName")} value={String(f.vendor_id ?? "")} disabled={!edit} onChange={(v) => set("vendor_id", v)}
                    options={[{ value: "", label: "—" }, ...(vendors.data?.items ?? []).map((v) => ({ value: v.id, label: v.name }))]} /> : <span />}
                </div>
                <div className="grid-2">
                  <TextField label={t("wo.hours")} type="number" value={String(f.labour_hours ?? "")} disabled={!edit} onChange={(v) => set("labour_hours", v)} />
                  <TextField label={t("wo.finished")} type="datetime-local" value={String(f.finished_at ?? "")} disabled={!edit} onChange={(v) => set("finished_at", v)} />
                </div>
              </div>
            </section>
          )}
          {w.status !== "reported" && w.status !== "cancelled" && (
            <PmParts title={t("wo.parts")} parts={parts} edit={edit} suggested={[]} siteId={w.site_id} assetId={w.asset_id} onChange={(p) => { setParts(p); setDirty(true); }} />
          )}
          {w.status !== "reported" && w.status !== "cancelled" && (
            <section className="panel">
              <div className="panel-head"><h3>{t("wo.sec.after")}</h3></div>
              <div className="panel-body stack">
                <label className="row small" style={{ gap: 8 }}><Switch checked={!!f.gmp_impact} disabled={!edit} onChange={(v) => set("gmp_impact", v)} label={t("wo.gmp")} /> {t("wo.gmp")}</label>
                {!!f.gmp_impact && ta("gmp_impact_note", t("wo.gmpNote"), 2)}
                <div className="row wrap" style={{ gap: 18 }}>
                  <label className="row small" style={{ gap: 8 }}><Switch checked={!!f.recal_needed} disabled={!edit} onChange={(v) => set("recal_needed", v)} label={t("wo.recal")} /> {t("wo.recal")}</label>
                  <label className="row small" style={{ gap: 8 }}><Switch checked={!!f.requal_needed} disabled={!edit} onChange={(v) => set("requal_needed", v)} label={t("wo.requal")} /> {t("wo.requal")}</label>
                </div>
                {ta("post_checks", t("wo.checks"), 2)}
              </div>
            </section>
          )}
        </div>
        <aside className="stack">
          <section className="panel">
            <div className="panel-head"><h3>{t("wo.side.times")}</h3></div>
            <div className="panel-body"><dl className="cm-facts">
              <div><dt>{t("wo.col.reported")}</dt><dd>{dateTime(w.reported_at)}</dd></div>
              <div><dt>{t("wo.side.started")}</dt><dd>{w.started_at ? dateTime(w.started_at) : "—"}</dd></div>
              <div><dt>{t("wo.finished")}</dt><dd>{w.finished_at ? dateTime(w.finished_at) : "—"}</dd></div>
              <div><dt>{t("wo.side.repair")}</dt><dd>{w.repair_h != null ? `${w.repair_h} h` : "—"}</dd></div>
              <div><dt>{t("wo.col.downtime")}</dt><dd>{w.downtime_h != null ? `${w.downtime_h} h` : "—"}</dd></div>
              {w.verified_at && <div><dt>{t("wo.side.verified")}</dt><dd>{dateTime(w.verified_at)} · {w.verified_by_name}{w.returned_to_service ? ` · ${t("wo.backInService")}` : ""}</dd></div>}
            </dl></div>
          </section>
          {w.signatures.length > 0 && (
            <section className="panel">
              <div className="panel-head"><h3>{t("wo.side.signatures")}</h3></div>
              <ul className="plain-list panel-body small" style={{ margin: 0 }}>{w.signatures.map((s) => (
                <li key={s.id}><strong>{s.user_name}</strong> · {dateTime(s.signed_at)}<div className="subtle">“{s.statement}”</div></li>))}</ul>
            </section>
          )}
          <section className="panel">
            <div className="panel-head"><h3>{t("wo.side.history")}</h3></div>
            {w.history.length === 0 ? <div className="panel-body small subtle">{t("wo.side.noHistory")}</div> : (
              <ul className="plain-list panel-body small" style={{ margin: 0 }}>{w.history.map((h) => (
                <li key={h.id}><Link to={`/maintenance/breakdowns/${h.id}`} className="mono-id">{h.number}</Link> · {dateTime(h.reported_at)}
                  {h.failure_category && <> · {t(`wo.cat.${h.failure_category}` as StringKey)}</>}<div className="subtle">{h.symptom}</div></li>))}</ul>
            )}
          </section>
        </aside>
      </div>

      {dlg === "start" && (canOut && out ? (
        <SignDialog title={t("wo.start")} meaning="out_of_service" submitLabel={t("wo.startSign")}
          lead={<label className="row small" style={{ gap: 8 }}><input type="checkbox" checked={out} onChange={(e) => setOut(e.target.checked)} /> {t("wo.takeOut")}</label>}
          onClose={() => setDlg(null)} onSign={(v) => act("start", { take_out_of_service: true, email: v.email, password: v.password }, t("wo.started"))} />
      ) : (
        <Dialog title={t("wo.start")} onClose={() => setDlg(null)} footer={<><Button onClick={() => setDlg(null)}>{t("common.cancel")}</Button>
          <Button variant="primary" busy={busy} onClick={async () => { setBusy(true); try { await act("start", { take_out_of_service: false }, t("wo.started")); } catch (e) { setErr(errorText(e, t)); setDlg(null); } finally { setBusy(false); } }}>{t("wo.start")}</Button></>}>
          {canOut && <label className="row small" style={{ gap: 8 }}><input type="checkbox" checked={out} onChange={(e) => setOut(e.target.checked)} /> {t("wo.takeOut")}</label>}
          <p className="small muted">{t("wo.startLead")}</p>
        </Dialog>
      ))}
      {dlg === "complete" && (
        <SignDialog title={t("wo.complete")} meaning="breakdown_completed" onClose={() => setDlg(null)}
          lead={parts.some((p) => p.spare_part_id) ? <span className="small muted">{t("wo.issueNote")}</span> : undefined}
          onSign={async (v) => { if (dirty) await save(true); await act("complete", v, t("wo.completed")); }} />
      )}
      {dlg === "verify" && (
        <SignDialog title={t("wo.verify")} meaning="breakdown_verified" onClose={() => setDlg(null)}
          lead={<div className="stack" style={{ gap: 8 }}>
            {w.asset_status === "out_of_service" && <label className="row small" style={{ gap: 8 }}><input type="checkbox" checked={ret} onChange={(e) => setRet(e.target.checked)} /> {t("wo.returnToService")}</label>}
            {ret && w.gate.length > 0 && w.asset_status === "out_of_service" && <Notice tone="warn">{t("wo.gateNote", { what: w.gate.map((g) => t(`wo.gate.${g}` as StringKey)).join(", ") })}</Notice>}
            <TextField label={t("wo.verifyNote")} value={note} onChange={setNote} maxLength={2000} />
          </div>}
          onSign={(v) => act("verify", { ...v, note: note.trim() || null, return_to_service: ret }, t("wo.verified"))} />
      )}
      {(dlg === "send_back" || dlg === "cancel") && <ReasonDialog title={t(dlg === "cancel" ? "wo.cancel" : "wo.sendBack")} onClose={() => setDlg(null)}
        onSubmit={(reason) => act(dlg === "cancel" ? "cancel" : "send-back", { reason }, t(dlg === "cancel" ? "wo.cancelledToast" : "wo.sentBack"))} />}
    </>
  );
}

function ReasonDialog({ title, onClose, onSubmit }: { title: string; onClose: () => void; onSubmit: (r: string) => Promise<void> }) {
  const { t } = useI18n();
  const [r, setR] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  return (
    <Dialog title={title} onClose={onClose} footer={<><Button onClick={onClose}>{t("common.cancel")}</Button>
      <Button variant="primary" busy={busy} disabled={r.trim().length < 3} onClick={async () => { setBusy(true); setErr(null); try { await onSubmit(r.trim()); } catch (e) { setErr(errorText(e, t)); setBusy(false); } }}>{title}</Button></>}>
      {err && <Notice tone="danger">{err}</Notice>}
      <TextField label={t("sign.reason")} value={r} onChange={setR} maxLength={500} />
    </Dialog>
  );
}

export function AssetBreakdowns({ assetId }: { assetId: string }) {
  const { t, dateTime } = useI18n();
  const d = useLoad(() => get<{ items: WoRow[] }>(`/api/work-orders?asset_id=${assetId}`), [assetId]);
  return (
    <section className="panel cm-sec">
      <div className="panel-head"><h3>{t("wo.assetTitle")}</h3><span className="spacer" />
        <Button size="sm" icon={<LuSiren />} onClick={() => navigate(`/maintenance/breakdowns?report=${assetId}`)}>{t("wo.report")}</Button></div>
      {!d.data ? <LoadingRows rows={2} cols={3} /> : d.data.items.length === 0 ? <div className="panel-body small subtle">{t("wo.side.noHistory")}</div> : (
        <ul className="plain-list panel-body small" style={{ margin: 0 }}>{d.data.items.slice(0, 10).map((w) => (
          <li key={w.id} className="row wrap" style={{ gap: 8 }}><Link to={`/maintenance/breakdowns/${w.id}`} className="mono-id">{w.number}</Link>
            <Badge tone={ST_TONE[w.status]} dot>{t(`wo.st.${w.status}` as StringKey)}</Badge><span className="subtle">{dateTime(w.reported_at)}</span>
            <span className="grow">{w.symptom}</span>{w.downtime_h != null && <span className="subtle">{w.downtime_h} h</span>}</li>))}</ul>
      )}
    </section>
  );
}

// The tests of a requalification task, each with its own record — date, in-house or contractor, who, report — and its own
// electronic signature. One contractor visit is entered once with "Apply to selected". A signed test is frozen until it
// is reopened with a reason.
import { useMemo, useRef, useState } from "react";
import { LuFileText, LuPencil, LuRotateCcw, LuSignature, LuUpload } from "react-icons/lu";
import { Badge, Button, Dialog, Notice, SelectField, Sheet, TextField, errorText, useLoad, useToast } from "./ui";
import { SignDialog } from "./work";
import { get, post, put, upload } from "../lib/api";
import { useI18n } from "../lib/i18n";
import type { QGrid } from "./QualGrid";

export interface QRecord {
  id: string | null; test_id: string; test_code: string; test_name: string; required: boolean; performed_date: string | null;
  performer: "internal" | "external"; vendor_id: string | null; vendor_name: string | null; performed_by_name: string | null;
  report_no: string | null; report_file_id: string | null; report_filename: string | null; remarks: string | null;
  status: "open" | "signed"; verdict: "pass" | "fail" | null; signed_at: string | null; signed_by_name: string | null; source: string;
  signature_id?: number | null;
  state: { verdict: "pass" | "fail" | null; complete: boolean; empty: boolean; incomplete: string[] };
}
interface Vendor { id: string; code: string; name: string }
interface Form { performed_date: string; performer: "internal" | "external"; vendor_id: string; performed_by_name: string; report_no: string;
  report_file_id: string; report_filename: string; remarks: string }
type Out = { impact_created?: { number: string } | null; deviation_created?: { number: string } | null } & Record<string, unknown>;

const s = (v: string | null | undefined) => v ?? "";
const toForm = (r: QRecord): Form => ({ performed_date: s(r.performed_date), performer: r.performer, vendor_id: s(r.vendor_id),
  performed_by_name: s(r.performed_by_name), report_no: s(r.report_no), report_file_id: s(r.report_file_id), report_filename: s(r.report_filename),
  remarks: s(r.remarks) });
const toBody = (f: Form) => ({ performed_date: f.performed_date || null, performer: f.performer, vendor_id: f.performer === "external" ? f.vendor_id || null : null,
  performed_by_name: f.performed_by_name.trim() || null, report_no: f.report_no.trim() || null, report_file_id: f.report_file_id || null,
  remarks: f.remarks.trim() || null });

export function QualTests({ taskId, grid, edit, beforeSign, onTask }: {
  taskId: string; grid: QGrid & { records?: QRecord[] }; edit: boolean; beforeSign: () => Promise<void>; onTask: (out: never) => void;
}) {
  const { t, date, dateTime } = useI18n();
  const toast = useToast();
  const vendors = useLoad(() => get<{ items: Vendor[] }>("/api/vendors"), []);
  const recs = (grid.records ?? []).filter((r) => !r.state.empty || r.status === "signed" || r.required);
  const [sel, setSel] = useState<Set<string>>(new Set());
  const [editing, setEditing] = useState<QRecord | null>(null);
  const [applying, setApplying] = useState(false);
  const [signing, setSigning] = useState<QRecord | null>(null);
  const [reopening, setReopening] = useState<QRecord | null>(null);
  const reports = useMemo(() => {
    const m = new Map<string, string>();
    for (const r of grid.records ?? []) if (r.report_file_id) m.set(r.report_file_id, r.report_filename ?? r.report_file_id);
    return [...m].map(([id, name]) => ({ id, name }));
  }, [grid.records]);
  if (!recs.length) return null;
  const open = recs.filter((r) => r.status !== "signed");
  const signed = recs.length - open.length;
  const toggle = (id: string) => setSel((x) => { const n = new Set(x); if (n.has(id)) n.delete(id); else n.add(id); return n; });
  const result = (r: QRecord) => {
    const st = r.state;
    if (st.empty) return <Badge>{t("qt.notDone")}</Badge>;
    if (!st.complete) return <Badge tone="warn">{t("qt.incomplete")}</Badge>;
    return st.verdict === "fail" ? <Badge tone="danger">{t("qt.fail")}</Badge> : <Badge tone="ok">{t("qt.pass")}</Badge>;
  };
  const who = (r: QRecord) => r.performer === "external"
    ? <>{r.vendor_name ?? "—"}<div className="small subtle">{t("qt.contractor")}{r.performed_by_name && r.performed_by_name !== r.vendor_name ? ` · ${r.performed_by_name}` : ""}</div></>
    : <>{r.performed_by_name ?? "—"}<div className="small subtle">{t("qt.inhouse")}</div></>;
  return (
    <section className="panel cm-qt">
      <div className="panel-head"><h3>{t("qt.title")}</h3>
        <span className="small muted">{t("qt.summary", { signed, n: recs.length })}</span>
        <span className="spacer" />
        {edit && open.length > 0 && <Button size="sm" disabled={!sel.size} onClick={() => setApplying(true)}>{t("qt.apply", { n: sel.size })}</Button>}
      </div>
      <p className="small muted panel-body" style={{ paddingBottom: 0 }}>{t("qt.lead")}</p>
      <div className="table-wrap">
        <table className="table">
          <thead><tr>
            {edit && <th className="cm-qt-check"><input type="checkbox" aria-label={t("qt.selectAll")} checked={open.length > 0 && open.every((r) => sel.has(r.test_id))}
              onChange={(e) => setSel(e.target.checked ? new Set(open.map((r) => r.test_id)) : new Set())} /></th>}
            <th>{t("qt.test")}</th><th>{t("qt.results")}</th><th>{t("qt.performed")}</th><th>{t("qt.report")}</th><th>{t("qt.signature")}</th>
            {edit && <th />}
          </tr></thead>
          <tbody>
            {recs.map((r) => (
              <tr key={r.test_id} className={r.status === "signed" ? "cm-qt-signed" : undefined}>
                {edit && <td className="cm-qt-check">{r.status !== "signed" && <input type="checkbox" aria-label={r.test_code} checked={sel.has(r.test_id)} onChange={() => toggle(r.test_id)} />}</td>}
                <td><span className="mono-id small">{r.test_code}</span><div className="small">{r.test_name}{!r.required && <span className="subtle"> · {t("qg.optional")}</span>}</div></td>
                <td>{result(r)}</td>
                <td className="small">{r.performed_date ? <><strong className="nowrap">{date(r.performed_date)}</strong><div>{who(r)}</div></> : <span className="subtle">—</span>}</td>
                <td className="small">{r.report_file_id ? <a className="file-chip cm-qt-rep" href={`/api/files/${r.report_file_id}/content`} target="_blank" rel="noopener"
                  title={r.report_filename ?? undefined}><LuFileText aria-hidden /><span>{r.report_no || r.report_filename}</span></a>
                  : r.report_no ? <span className="nowrap">{r.report_no}</span> : <span className="subtle">—</span>}</td>
                <td className="small">{r.status === "signed"
                  ? <><Badge tone="ok" dot>{t("qt.signed")}</Badge><div className="subtle">{r.signed_by_name}{r.signed_at ? ` · ${dateTime(r.signed_at)}` : ""}
                    {r.source === "demo" && !r.signature_id ? ` · ${t("qt.demo")}` : ""}</div></>
                  : <span className="subtle">{t("qt.notSigned")}</span>}</td>
                {edit && <td className="nowrap cm-qt-act">
                  {r.status !== "signed" ? <>
                    <Button size="sm" variant="ghost" iconOnly icon={<LuPencil />} aria-label={t("qt.edit")} title={t("qt.edit")} onClick={() => setEditing(r)} />
                    <Button size="sm" variant="primary" icon={<LuSignature />} disabled={!r.state.complete || !r.performed_date}
                      title={!r.state.complete ? t("qt.needResults") : !r.performed_date ? t("qt.needDate") : undefined}
                      onClick={() => setSigning(r)}>{t("qt.sign")}</Button>
                  </> : <Button size="sm" variant="ghost" iconOnly icon={<LuRotateCcw />} aria-label={t("qt.reopen")} title={t("qt.reopen")} onClick={() => setReopening(r)} />}
                </td>}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {editing && <RecordSheet title={`${editing.test_code} – ${editing.test_name}`} init={toForm(editing)} vendors={vendors.data?.items ?? []} reports={reports}
        onClose={() => setEditing(null)}
        onSave={async (f) => { onTask(await put(`/api/tasks/${taskId}/qual-tests/${editing.test_id}`, toBody(f)) as never); setEditing(null); toast(t("qt.saved")); }} />}
      {applying && <RecordSheet apply title={t("qt.applyTitle", { n: sel.size })} codes={recs.filter((r) => sel.has(r.test_id)).map((r) => r.test_code)}
        init={{ ...toForm(recs.find((r) => sel.has(r.test_id))!), remarks: "" }} vendors={vendors.data?.items ?? []} reports={reports} onClose={() => setApplying(false)}
        onSave={async (f, fields) => {
          onTask(await post(`/api/tasks/${taskId}/qual-tests/apply`, { test_ids: [...sel], fields, values: toBody(f) }) as never);
          setApplying(false); setSel(new Set()); toast(t("qt.saved"));
        }} />}
      {signing && <SignDialog title={t("qt.signTitle", { code: signing.test_code })} meaning="qualification_test_signed" onClose={() => setSigning(null)}
        lead={<>{signing.test_name} · {signing.state.verdict === "fail" ? t("qt.fail") : t("qt.pass")} · {signing.performed_date ? date(signing.performed_date) : ""}
          {signing.state.verdict === "fail" && <Notice tone="warn">{t("qt.failNote")}</Notice>}</>}
        onSign={async (v) => {
          await beforeSign();
          const out = await post<Out>(`/api/tasks/${taskId}/qual-tests/${signing.test_id}/sign`, v);
          onTask(out as never);
          toast(out.impact_created ? (out.deviation_created ? t("qt.signedFailDev", { ia: out.impact_created.number, dev: out.deviation_created.number })
            : t("qt.signedFail", { ia: out.impact_created.number })) : t("qt.signedOk", { code: signing.test_code }));
        }} />}
      {reopening && <ReopenDialog code={reopening.test_code} onClose={() => setReopening(null)}
        onReopen={async (reason) => { onTask(await post(`/api/tasks/${taskId}/qual-tests/${reopening.test_id}/reopen`, { reason }) as never); setReopening(null); }} />}
    </section>
  );
}

type Field = "performed_date" | "performer" | "performed_by_name" | "report_no" | "report_file_id";

function RecordSheet({ title, init, vendors, reports, onClose, onSave, apply, codes }: {
  title: string; init: Form; vendors: Vendor[]; reports: { id: string; name: string }[]; onClose: () => void;
  onSave: (f: Form, fields: Field[]) => Promise<void>; apply?: boolean; codes?: string[];
}) {
  const { t } = useI18n();
  const [f, setF] = useState<Form>(init);
  const [use, setUse] = useState<Set<Field>>(new Set(["performed_date", "performer", "report_no", "report_file_id"]));
  const [busy, setBusy] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const fileRef = useRef<HTMLInputElement>(null);
  const set = (k: keyof Form, v: string) => setF((x) => ({ ...x, [k]: v }));
  const on = (k: Field) => !apply || use.has(k);
  const tick = (k: Field) => apply ? <input type="checkbox" className="cm-qt-use" aria-label={t("qt.applyField")} checked={use.has(k)}
    onChange={() => setUse((u) => { const n = new Set(u); if (n.has(k)) n.delete(k); else n.add(k); return n; })} /> : null;
  const up = async (file: File) => {
    setBusy("up"); setErr(null);
    try { const m = await upload<{ id: string; filename: string }>(file, file.name, "certificate"); setF((x) => ({ ...x, report_file_id: m.id, report_filename: m.filename })); }
    catch (e) { setErr(errorText(e, t)); } finally { setBusy(null); }
  };
  const ok = (!on("performer") || f.performer === "internal" || !!f.vendor_id) && (!apply || use.size > 0);
  const save = async () => {
    setBusy("save"); setErr(null);
    try { await onSave(f, [...use]); } catch (e) { setErr(errorText(e, t)); setBusy(null); }
  };
  const opts = [...reports];
  if (f.report_file_id && !opts.some((o) => o.id === f.report_file_id)) opts.push({ id: f.report_file_id, name: f.report_filename || f.report_file_id });
  return (
    <Sheet title={title} lead={apply ? <>{t("qt.applyLead")} <span className="mono-id small">{codes?.join(", ")}</span></> : undefined} onClose={onClose} onSubmit={save}
      footer={<><Button onClick={onClose}>{t("common.cancel")}</Button><Button type="submit" variant="primary" busy={busy === "save"} disabled={!ok}>{t("common.save")}</Button></>}>
      {err && <Notice tone="danger">{err}</Notice>}
      <div className={`cm-qt-field ${on("performed_date") ? "" : "off"}`}>{tick("performed_date")}
        <TextField label={t("qt.date")} type="date" max={new Date().toISOString().slice(0, 10)} value={f.performed_date} onChange={(v) => set("performed_date", v)} /></div>
      <div className={`cm-qt-field ${on("performer") ? "" : "off"}`}>{tick("performer")}
        <div className="field grow"><span className="field-label">{t("qt.by")}</span>
          <div className="seg" role="group">
            {(["external", "internal"] as const).map((k) => <button key={k} type="button" aria-pressed={f.performer === k} onClick={() => set("performer", k)}>
              {t(k === "external" ? "qt.contractor" : "qt.inhouse")}</button>)}
          </div>
          {f.performer === "external" && <SelectField label={t("qt.contractorName")} value={f.vendor_id} onChange={(v) => set("vendor_id", v)}
            options={[{ value: "", label: "—" }, ...vendors.map((v) => ({ value: v.id, label: `${v.name} (${v.code})` }))]} />}
        </div></div>
      <div className={`cm-qt-field ${on("performed_by_name") ? "" : "off"}`}>{apply && tick("performed_by_name")}
        <TextField label={f.performer === "external" ? t("qt.engineer") : t("qt.person")} value={f.performed_by_name} onChange={(v) => set("performed_by_name", v)} maxLength={160} /></div>
      <div className={`cm-qt-field ${on("report_no") ? "" : "off"}`}>{tick("report_no")}
        <TextField label={t("qt.reportNo")} value={f.report_no} onChange={(v) => set("report_no", v)} maxLength={120} /></div>
      <div className={`cm-qt-field ${on("report_file_id") ? "" : "off"}`}>{tick("report_file_id")}
        <div className="field grow"><span className="field-label">{t("qt.reportFile")}</span>
          <div className="row wrap" style={{ gap: 6 }}>
            {opts.length > 0 && <select className="select" aria-label={t("qt.reportFile")} value={f.report_file_id}
              onChange={(e) => { const o = opts.find((x) => x.id === e.target.value); setF((x) => ({ ...x, report_file_id: e.target.value, report_filename: o?.name ?? "" })); }}>
              <option value="">—</option>{opts.map((o) => <option key={o.id} value={o.id}>{o.name}</option>)}</select>}
            <Button size="sm" icon={<LuUpload />} busy={busy === "up"} onClick={() => fileRef.current?.click()}>{t("qt.upload")}</Button>
            <input ref={fileRef} type="file" hidden accept="application/pdf,image/*" onChange={(e) => { const x = e.target.files?.[0]; if (x) up(x); e.target.value = ""; }} />
          </div></div></div>
      {!apply && <div className="field"><label htmlFor="qt-remarks">{t("task.remarks")}</label>
        <textarea id="qt-remarks" className="textarea" value={f.remarks} maxLength={2000} onChange={(e) => set("remarks", e.target.value)} /></div>}
    </Sheet>
  );
}

function ReopenDialog({ code, onClose, onReopen }: { code: string; onClose: () => void; onReopen: (reason: string) => Promise<void> }) {
  const { t } = useI18n();
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  return (
    <Dialog title={t("qt.reopenTitle", { code })} onClose={onClose} footer={<>
      <Button onClick={onClose}>{t("common.cancel")}</Button>
      <Button variant="danger" busy={busy} disabled={reason.trim().length < 3} onClick={async () => {
        setBusy(true); setErr(null);
        try { await onReopen(reason.trim()); } catch (e) { setErr(errorText(e, t)); setBusy(false); }
      }}>{t("qt.reopen")}</Button></>}>
      {err && <Notice tone="danger">{err}</Notice>}
      <p className="small muted">{t("qt.reopenLead")}</p>
      <TextField label={t("sign.reason")} value={reason} onChange={setReason} maxLength={500} />
    </Dialog>
  );
}

// The results grid of a qualification task: one card per subject (system, room, filter, equipment, point of use),
// one block per test, one row per sampling location. Values are checked against the limits as they are typed;
// the server evaluation (location counts, evidence, verdict) is shown after saving.
import { useRef, useState } from "react";
import { LuCheck, LuFan, LuFilm, LuPaperclip, LuPlus, LuSparkles, LuTrash2, LuX } from "react-icons/lu";
import { Badge, Button, Notice, Sheet, useToast, errorText } from "./ui";
import { post, upload } from "../lib/api";
import { useI18n } from "../lib/i18n";
import type { StringKey } from "../lib/strings";
import type { QRecord } from "./QualTests";
import { OV_TONE, VideoReviewDialog, VideoReviewSheet, guessStudy, isVideo, type ReviewRow } from "./VideoReview";

export interface QParam { key: string; name: string; unit: string | null; optional?: boolean;
  criteria: { mode?: string; low?: number; high?: number; ref?: string; minus?: number; plus?: number; by_grade?: Record<string, { low?: number; high?: number }>;
    low_field?: string; high_field?: string } }
export interface QTest { id: string; seq: number; code: string; name: string; name_ar: string | null; level: Level; state: "at_rest" | "in_operation" | null;
  grades: string[]; unidirectional_only: boolean; locations: "one" | "fixed" | "iso14644" | "free"; n_locations: number | null;
  result_type: "values" | "passfail" | "visual"; parameters: QParam[]; evidence: "none" | "optional" | "required"; method_ref: string | null;
  required: boolean; notes: string | null }
export type Level = "system" | "room" | "filter" | "equipment" | "point";
export interface QSubject { key: string; asset_id: string | null; room_id: string | null; role: Level; code: string; name_en: string; name_ar: string | null;
  grade: string | null; room: { area_m2: number | null; unidirectional: boolean } | null }
export type BlockStatus = "pass" | "fail" | "missing" | "too_few_locations" | "evidence_missing" | "skipped";
export interface QRow { seq: number; location: string | null; vals: Record<string, number | null>; outcome: "pass" | "fail" | null; file_id: string | null;
  filename?: string | null; mime?: string | null; notes: string | null; source?: string;
  eval?: { status: string; params: Record<string, { value: number | null; low: number | null; high: number | null; status: string }> } }
export interface QBlock { test_id: string; subject: string; status: BlockStatus; required_locations: number; warning: string | null;
  limits: Record<string, { low: number | null; high: number | null }>; rows: QRow[] }
export interface QGrid { tests: QTest[]; subjects: QSubject[]; blocks: QBlock[]; verdict_preview: "pass" | "fail" | null;
  counts: Record<BlockStatus, number>; records?: QRecord[]; video_reviews?: ReviewRow[] }

export interface ERow { seq: number; location: string; vals: Record<string, string>; outcome: "pass" | "fail" | null; file_id: string | null;
  filename: string | null; notes: string }
export type EditState = Record<string, ERow[]>;
export const bkey = (b: { test_id: string; subject: string }) => `${b.test_id}|${b.subject}`;

/** Editable rows from the server grid, padded to the required number of locations. */
export function toEdit(g: QGrid, pad: boolean): EditState {
  const out: EditState = {};
  for (const b of g.blocks) {
    const rows: ERow[] = b.rows.map((r) => ({ seq: r.seq, location: r.location ?? "", outcome: r.outcome, file_id: r.file_id, filename: r.filename ?? null,
      notes: r.notes ?? "", vals: Object.fromEntries(Object.entries(r.vals ?? {}).map(([k, v]) => [k, v === null || v === undefined ? "" : String(v)])) }));
    if (pad) {
      let n = rows.reduce((m, r) => Math.max(m, r.seq), 0);
      while (rows.length < Math.max(1, b.required_locations)) {
        n += 1;
        rows.push({ seq: n, location: b.required_locations > 1 ? `L${n}` : "", vals: {}, outcome: null, file_id: null, filename: null, notes: "" });
      }
    }
    out[bkey(b)] = rows;
  }
  return out;
}

export function toBody(g: QGrid, e: EditState) {
  const num = (v: string) => { const x = v.trim().replace(",", "."); return x === "" || Number.isNaN(Number(x)) ? null : Number(x); };
  const signed = new Set((g.records ?? []).filter((r) => r.status === "signed").map((r) => r.test_id));
  return { blocks: g.blocks.filter((b) => !signed.has(b.test_id)).map((b) => ({ test_id: b.test_id, subject: b.subject,
    rows: (e[bkey(b)] ?? []).map((r) => ({ seq: r.seq, location: r.location.trim() || null, outcome: r.outcome, file_id: r.file_id, notes: r.notes.trim() || null,
      vals: Object.fromEntries(Object.entries(r.vals).map(([k, v]) => [k, num(v)])) })) })) };
}

export const validGrid = (e: EditState) => Object.values(e).every((rows) => rows.every((r) => Object.values(r.vals).every((v) => {
  const x = v.trim().replace(",", "."); return x === "" || !Number.isNaN(Number(x));
})));

const ST_TONE: Record<string, "ok" | "danger" | "warn" | undefined> = { pass: "ok", fail: "danger", missing: undefined, too_few_locations: "warn",
  evidence_missing: "warn", skipped: undefined };

function cellState(v: string, lo: number | null, hi: number | null): "pass" | "fail" | null {
  const x = v.trim().replace(",", ".");
  if (x === "" || Number.isNaN(Number(x)) || (lo === null && hi === null)) return null;
  const n = Number(x);
  return (lo === null || n >= lo - 1e-12) && (hi === null || n <= hi + 1e-12) ? "pass" : "fail";
}

export function QualGrid({ grid, edit: editAll, value, onChange, taskId, onReviewed }: { grid: QGrid; edit: boolean; value: EditState;
  onChange: (e: EditState) => void; taskId?: string; onReviewed?: () => void }) {
  const [reviewing, setReviewing] = useState<null | { testId: string; subject: string; fileId: string; filename: string; study: ReturnType<typeof guessStudy> }>(null);
  const [showing, setShowing] = useState<string | null>(null);
  const saved = new Set(grid.blocks.flatMap((b) => b.rows.map((r) => r.file_id)).filter(Boolean) as string[]);
  const signedTests = new Set((grid.records ?? []).filter((r) => r.status === "signed").map((r) => r.test_id));
  const { t, lang, qty } = useI18n();
  const toast = useToast();
  const [hidePassed, setHidePassed] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);
  const [target, setTarget] = useState<{ key: string; i: number } | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const tests = Object.fromEntries(grid.tests.map((x) => [x.id, x]));
  const tname = (x: QTest) => (lang === "ar" && x.name_ar ? x.name_ar : x.name);
  const setRows = (key: string, rows: ERow[]) => onChange({ ...value, [key]: rows });
  const setRow = (key: string, i: number, patch: Partial<ERow>) => setRows(key, (value[key] ?? []).map((r, j) => (j === i ? { ...r, ...patch } : r)));
  const fmt = (v: number | null) => (v === null || v === undefined ? "" : qty(v, 6));
  const range = (lo: number | null, hi: number | null, unit: string | null) =>
    lo === null && hi === null ? t("qg.noLimit") : lo !== null && hi !== null ? `${fmt(lo)} – ${fmt(hi)}${unit ? ` ${unit}` : ""}`
      : lo !== null ? `≥ ${fmt(lo)}${unit ? ` ${unit}` : ""}` : `≤ ${fmt(hi)}${unit ? ` ${unit}` : ""}`;

  const attach = async (f: File) => {
    if (!target) return;
    setBusy(`${target.key}#${target.i}`);
    try {
      const m = await upload<{ id: string; filename: string }>(f, f.name, "attachment");
      setRow(target.key, target.i, { file_id: m.id, filename: m.filename });
    } catch (e) { toast(errorText(e, t)); } finally { setBusy(null); setTarget(null); }
  };

  if (!grid.tests.length) return <section className="panel"><div className="panel-body"><Notice>{t("qg.noProtocol")}</Notice></div></section>;
  if (!grid.blocks.length) return <section className="panel"><div className="panel-body"><Notice tone="warn">{t("qg.noSubjects")}</Notice></div></section>;
  const c = grid.counts;
  return (
    <section className="panel cm-qg">
      <div className="panel-head"><h3>{t("qg.title")}</h3>
        <span className="small muted">{t("qg.summary", { pass: c.pass, fail: c.fail, missing: c.missing + c.too_few_locations + c.evidence_missing })}</span>
        <span className="spacer" />
        <Button size="sm" variant="ghost" onClick={() => setHidePassed(!hidePassed)}>{hidePassed ? t("qg.expand") : t("qg.collapse")}</Button>
      </div>
      <input ref={fileRef} type="file" hidden accept="application/pdf,image/*,video/mp4,video/quicktime,video/webm"
        onChange={(e) => { const f = e.target.files?.[0]; if (f) attach(f); e.target.value = ""; }} />
      {reviewing && taskId && <VideoReviewDialog taskId={taskId} testId={reviewing.testId} subject={reviewing.subject} fileId={reviewing.fileId}
        filename={reviewing.filename} initial={reviewing.study} onClose={() => setReviewing(null)}
        onDone={(id) => { setReviewing(null); setShowing(id); onReviewed?.(); }} />}
      {showing && <VideoReviewSheet id={showing} onClose={() => setShowing(null)} />}
      {grid.subjects.map((s) => {
        const blocks = grid.blocks.filter((b) => b.subject === s.key && !(hidePassed && b.status === "pass"));
        if (!blocks.length) return null;
        return (
          <div key={s.key} className={`cm-qg-subj role-${s.role}`}>
            <div className="cm-qg-subj-head">
              <Badge>{t(`qg.level.${s.role}` as StringKey)}</Badge>
              <strong className="mono-id">{s.code}</strong>
              <span className="muted">{lang === "ar" && s.name_ar ? s.name_ar : s.name_en}</span>
              {s.role === "room" && <Badge tone={s.grade === "A" || s.grade === "B" ? "brand" : undefined}>{s.grade && s.grade !== "none" ? t("qg.grade", { g: s.grade }) : t("qg.gradeNone")}</Badge>}
              {s.room?.unidirectional && <Badge><LuFan aria-hidden /> {t("qg.unidirectional")}</Badge>}
            </div>
            {blocks.map((b) => {
              const tst = tests[b.test_id];
              const key = bkey(b);
              const locked = signedTests.has(b.test_id);
              const edit = editAll && !locked;            // a signed test is frozen until it is reopened
              const rows = value[key] ?? [];
              const values = tst.result_type === "values";
              const evid = tst.evidence !== "none";
              const need = tst.locations === "iso14644" && s.room?.area_m2
                ? t("qg.needIso", { n: b.required_locations, area: qty(s.room.area_m2, 2) }) : b.required_locations > 1 ? t("qg.need", { n: b.required_locations }) : null;
              return (
                <div key={key} className={`cm-qg-block st-${b.status}`}>
                  <div className="cm-qg-block-head">
                    <span className="mono-id small subtle">{tst.code}</span>
                    <strong>{tname(tst)}</strong>
                    {tst.state && <span className="small muted">· {t(`qg.state.${tst.state}` as StringKey)}</span>}
                    {!tst.required && <span className="small subtle">· {t("qg.optional")}</span>}
                    <span className="spacer" />
                    {need && <span className="small muted">{need}</span>}
                    {locked && <Badge tone="ok">{t("qt.signed")}</Badge>}
                    <Badge tone={ST_TONE[b.status]} dot>{t(`qg.st.${b.status}` as StringKey)}</Badge>
                  </div>
                  {(tst.method_ref || tst.notes) && <div className="small subtle cm-qg-ref">{[tst.method_ref, tst.notes].filter(Boolean).join(" · ")}</div>}
                  {b.warning === "area_missing" && <div className="small text-warn">{t("qg.areaMissing")}</div>}
                  <div className="table-wrap">
                    <table className="table edit-table cm-qg-table">
                      <thead><tr>
                        <th className="num">#</th><th>{t("qg.location")}</th>
                        {values ? tst.parameters.map((p) => (
                          <th key={p.key} className="num">{p.name}{p.unit ? ` (${p.unit})` : ""}
                            <div className="small subtle cm-qg-lim">{p.criteria.mode === "pct_of"
                              ? t("qp.c.pctSym", { pct: p.criteria.plus ?? 0, ref: tst.parameters.find((q) => q.key === p.criteria.ref)?.name ?? "" })
                              : range(b.limits[p.key]?.low ?? null, b.limits[p.key]?.high ?? null, null)}</div></th>
                        )) : <th>{t("qg.outcome")}</th>}
                        {evid && <th>{t("qg.evidence")}{tst.evidence === "required" ? " *" : ""}</th>}
                        {edit && <th />}
                      </tr></thead>
                      <tbody>
                        {rows.map((r, i) => {
                          const ev = b.rows.find((y) => y.seq === r.seq)?.eval;
                          return (
                            <tr key={r.seq}>
                              <td className="num subtle">{i + 1}</td>
                              <td>{edit ? <input className="input cell-input cm-loc" aria-label={t("qg.location")} value={r.location} maxLength={100}
                                onChange={(e) => setRow(key, i, { location: e.target.value })} /> : (r.location || <span className="subtle">—</span>)}</td>
                              {values ? tst.parameters.map((p) => {
                                let lo = b.limits[p.key]?.low ?? null, hi = b.limits[p.key]?.high ?? null;
                                if (p.criteria.mode === "pct_of" && p.criteria.ref) {
                                  const ref = Number((r.vals[p.criteria.ref] ?? "").replace(",", "."));
                                  if (r.vals[p.criteria.ref] && !Number.isNaN(ref)) { lo = ref * (1 - (p.criteria.minus ?? 0) / 100); hi = ref * (1 + (p.criteria.plus ?? 0) / 100); }
                                }
                                const v = r.vals[p.key] ?? "";
                                const st = cellState(v, lo, hi) ?? (ev?.params[p.key]?.status === "fail" ? "fail" : null);
                                return (
                                  <td key={p.key} className={`num ${st === "fail" ? "cm-cell-bad" : st === "pass" ? "cm-cell-ok" : ""}`}>
                                    {edit ? <input className={`input cell-input ${v && Number.isNaN(Number(v.replace(",", "."))) ? "bad" : ""}`} inputMode="decimal" dir="ltr"
                                      aria-label={`${p.name} ${r.location || i + 1}`} value={v}
                                      onChange={(e) => setRow(key, i, { vals: { ...r.vals, [p.key]: e.target.value } })} />
                                      : <span>{v === "" ? "–" : qty(Number(v), 6)}</span>}
                                  </td>
                                );
                              }) : (
                                <td>{edit ? (
                                  <div className="seg cm-qg-pf" role="group" aria-label={t("qg.outcome")}>
                                    <button type="button" aria-pressed={r.outcome === "pass"} onClick={() => setRow(key, i, { outcome: r.outcome === "pass" ? null : "pass" })}><LuCheck aria-hidden /> {t("qg.pass")}</button>
                                    <button type="button" aria-pressed={r.outcome === "fail"} onClick={() => setRow(key, i, { outcome: r.outcome === "fail" ? null : "fail" })}><LuX aria-hidden /> {t("qg.fail")}</button>
                                  </div>
                                ) : r.outcome ? <Badge tone={r.outcome === "pass" ? "ok" : "danger"}>{t(`qg.${r.outcome}` as StringKey)}</Badge> : <span className="subtle">—</span>}</td>
                              )}
                              {evid && <td className="cm-qg-evcell">
                                {r.file_id && <a className="file-chip" href={`/api/files/${r.file_id}/content`} target="_blank" rel="noopener">
                                  {tst.result_type === "visual" ? <LuFilm aria-hidden /> : <LuPaperclip aria-hidden />}{r.filename ?? t("qg.evidence")}</a>}
                                {r.file_id && taskId && isVideo(r.filename) && (() => {
                                  const done = (grid.video_reviews ?? []).filter((v) => v.test_id === b.test_id && v.subject_key === b.subject && v.file_id === r.file_id);
                                  const sub = grid.subjects.find((x) => x.key === b.subject)!;
                                  return <>
                                    {done[0] && <button type="button" className="cm-vr-chip" onClick={() => setShowing(done[0].id)}>
                                      <Badge tone={OV_TONE[done[0].overall]} dot>{t(`vr.o.${done[0].overall}` as StringKey)}</Badge>{done[0].disagreement && <LuX className="text-danger" aria-label={t("vr.disagreeShort")} />}</button>}
                                    <Button size="sm" variant="ghost" icon={<LuSparkles />} disabled={!saved.has(r.file_id!)} title={saved.has(r.file_id!) ? undefined : t("vr.saveFirst")}
                                      onClick={() => setReviewing({ testId: b.test_id, subject: b.subject, fileId: r.file_id!, filename: r.filename ?? "",
                                        study: guessStudy(sub.role, `${sub.name_en} ${sub.code}`, sub.room?.unidirectional) })}>{t(done[0] ? "vr.again" : "vr.button")}</Button>
                                  </>;
                                })()}
                                {edit && <Button size="sm" variant="ghost" icon={<LuPaperclip />} busy={busy === `${key}#${i}`}
                                  onClick={() => { setTarget({ key, i }); fileRef.current?.click(); }}>{r.file_id ? "" : t("qg.attach")}</Button>}
                                {!r.file_id && !edit && <span className="subtle">—</span>}
                              </td>}
                              {edit && <td><Button size="sm" variant="ghost" iconOnly aria-label={t("qg.removeLocation")} icon={<LuTrash2 />}
                                onClick={() => setRows(key, rows.filter((_, j) => j !== i))} /></td>}
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                  {edit && (tst.locations !== "one" || rows.length === 0) && (
                    <Button size="sm" variant="ghost" icon={<LuPlus />} onClick={() => {
                      const n = rows.reduce((m, r) => Math.max(m, r.seq), 0) + 1;
                      setRows(key, [...rows, { seq: n, location: `L${n}`, vals: {}, outcome: null, file_id: null, filename: null, notes: "" }]);
                    }}>{t("qg.addLocation")}</Button>
                  )}
                </div>
              );
            })}
          </div>
        );
      })}
    </section>
  );
}

// ------------------------------------------------------------------ AI reading of the contractor's report
export interface ReportOut { test_ids?: string[]; file_id?: string | null; suggestion: { id: string }; blocks: { test_id: string; subject: string; rows: QRow[] }[];
  unmatched: { test: string | null; printed: string; location: string }[]; disagree: { test: string; subject: string; location: string | null; commach: string; report: string }[];
  pages: { page: number; kind: string; title?: string | null }[]; report_no: string | null; notes: string; pages_read: number }

/** Put the AI's blocks into the editable grid (replacing those blocks' rows). */
export function applyReport(e: EditState, r: ReportOut): EditState {
  const out = { ...e };
  for (const b of r.blocks) {
    out[bkey(b)] = b.rows.map((x, i) => ({ seq: i + 1, location: x.location ?? "", outcome: x.outcome, file_id: null, filename: null, notes: "",
      vals: Object.fromEntries(Object.entries(x.vals ?? {}).map(([k, v]) => [k, v === null || v === undefined ? "" : String(v)])) }));
  }
  return out;
}

export function ReportDialog({ taskId, report, grid, onClose, onRead }: { taskId: string; report: { id: string; filename: string } | null; grid: QGrid;
  onClose: () => void; onRead: (r: ReportOut) => void }) {
  const { t } = useI18n();
  const [files, setFiles] = useState<{ id: string; filename: string }[]>(report ? [report] : []);
  const [first, setFirst] = useState("1");
  const [last, setLast] = useState("40");
  const [busy, setBusy] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [out, setOut] = useState<ReportOut | null>(null);
  const ref = useRef<HTMLInputElement>(null);
  const tests = Object.fromEntries(grid.tests.map((x) => [x.id, x]));
  const subs = Object.fromEntries(grid.subjects.map((x) => [x.key, x]));
  const openTests = (grid.records ?? []).filter((r) => r.status !== "signed");
  const [pick, setPick] = useState<Set<string>>(new Set((openTests.some((r) => r.performer === "external") ? openTests.filter((r) => r.performer === "external") : openTests).map((r) => r.test_id)));
  const add = async (list: FileList) => {
    setBusy("upload"); setErr(null);
    try {
      const got: { id: string; filename: string }[] = [];
      for (const f of Array.from(list)) got.push(await upload<{ id: string; filename: string }>(f, f.name, "certificate"));
      setFiles((x) => [...x, ...got]);
    } catch (e) { setErr(errorText(e, t)); } finally { setBusy(null); }
  };
  const read = async () => {
    setBusy("read"); setErr(null);
    try {
      const r = await post<ReportOut>(`/api/tasks/${taskId}/qual-report`, { file_ids: files.map((f) => f.id), first_page: Number(first) || 1,
        last_page: Number(last) || 40, ...(grid.records ? { test_ids: [...pick] } : {}) });
      setOut({ ...r, test_ids: [...pick], file_id: files[0]?.id ?? null });
    } catch (e) { setErr(errorText(e, t)); } finally { setBusy(null); }
  };
  const values = out ? out.blocks.reduce((n, b) => n + b.rows.length, 0) : 0;
  return (
    <Sheet wide title={t("qr.title")} lead={t("qr.lead")} onClose={onClose}
      footer={<><Button onClick={onClose}>{t("common.cancel")}</Button>
        <Button variant="primary" disabled={!out || !out.blocks.length} onClick={() => out && onRead(out)}>{t("qr.apply")}</Button></>}>
        <div className="stack">
          {err && <Notice tone="danger">{err}</Notice>}
          <div className="row wrap" style={{ gap: 6 }}>
            {files.map((f) => <span key={f.id} className="file-chip"><LuPaperclip aria-hidden />{f.filename}
              <button type="button" className="cm-chip-x" aria-label={t("common.delete")} onClick={() => setFiles(files.filter((x) => x.id !== f.id))}><LuX /></button></span>)}
            <Button size="sm" icon={<LuPlus />} busy={busy === "upload"} onClick={() => ref.current?.click()}>{t("qr.add")}</Button>
            <input ref={ref} type="file" hidden multiple accept="application/pdf,image/*" onChange={(e) => { if (e.target.files?.length) add(e.target.files); e.target.value = ""; }} />
          </div>
          {openTests.length > 0 && <fieldset className="cm-qr-tests">
            <legend className="field-label">{t("qr.tests")}</legend>
            <div className="row wrap" style={{ gap: "4px 14px" }}>
              {openTests.map((r) => <label key={r.test_id} className="small row" style={{ gap: 4 }}>
                <input type="checkbox" checked={pick.has(r.test_id)} onChange={() => setPick((x) => { const n = new Set(x); if (n.has(r.test_id)) n.delete(r.test_id); else n.add(r.test_id); return n; })} />
                <span className="mono-id">{r.test_code}</span></label>)}
            </div>
          </fieldset>}
          <div className="row wrap" style={{ gap: 8, alignItems: "flex-end" }}>
            <label className="field" style={{ maxWidth: 120 }}><span className="field-label">{t("qr.first")}</span>
              <input className="input" inputMode="numeric" value={first} onChange={(e) => setFirst(e.target.value)} /></label>
            <label className="field" style={{ maxWidth: 120 }}><span className="field-label">{t("qr.last")}</span>
              <input className="input" inputMode="numeric" value={last} onChange={(e) => setLast(e.target.value)} /></label>
            <span className="small muted grow">{t("qr.pagesHint")}</span>
            <Button variant="primary" busy={busy === "read"} disabled={!files.length || (openTests.length > 0 && !pick.size)} onClick={read}>{busy === "read" ? t("qr.reading") : t("qr.read")}</Button>
          </div>
          {out && <>
            <Notice tone={values ? "ok" : "warn"}>{t("qr.summary", { values, blocks: out.blocks.length, pages: out.pages_read })}{out.report_no ? ` · ${out.report_no}` : ""}</Notice>
            {out.disagree.length > 0 && <Notice tone="danger"><strong>{t("qr.disagree")}</strong>
              <ul className="cm-man-warn">{out.disagree.map((d, i) => <li key={i}>{d.subject} · {d.test}{d.location ? ` · ${d.location}` : ""}: {t("qr.disagreeLine", {
                commach: t(`qg.st.${d.commach}` as StringKey), report: t(`qg.st.${d.report}` as StringKey) })}</li>)}</ul></Notice>}
            {out.unmatched.length > 0 && <Notice tone="warn"><strong>{t("qr.unmatched", { n: out.unmatched.length })}</strong>
              <ul className="cm-man-warn">{out.unmatched.slice(0, 30).map((u, i) => <li key={i}>{u.printed || "?"}{u.test ? ` · ${u.test}` : ""}{u.location ? ` · ${u.location}` : ""}</li>)}</ul>
              <div className="small">{t("qr.unmatchedHint")}</div></Notice>}
            {out.notes && <p className="small muted">{out.notes}</p>}
            <div className="table-wrap"><table className="table">
              <thead><tr><th>{t("qp.col.test")}</th><th>{t("rm.col.room")}</th><th className="num">{t("qr.rows")}</th></tr></thead>
              <tbody>{out.blocks.map((b) => <tr key={bkey(b)}><td className="small">{tests[b.test_id]?.code} · {tests[b.test_id]?.name}</td>
                <td className="mono-id small">{subs[b.subject]?.code}</td><td className="num">{b.rows.length}</td></tr>)}</tbody>
            </table></div>
          </>}
        </div>
    </Sheet>
  );
}

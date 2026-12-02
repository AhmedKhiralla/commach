// AI review of a smoke study video: choose the study type, run, and read the review — timeline with stills, checklist
// for the study type, recording technique, ComMach's own identity and pressure-gauge checks, and whether it agrees with
// the result recorded. Advice for the person who signs the test; it never sets a result.
import { useState } from "react";
import { LuCircleCheck, LuCircleHelp, LuCircleX, LuFilm, LuSparkles } from "react-icons/lu";
import { Badge, Button, Dialog, LoadError, Notice, Sheet, errorText, useLoad } from "./ui";
import { get, post } from "../lib/api";
import { useI18n } from "../lib/i18n";
import type { StringKey } from "../lib/strings";

export type Study = "laf_horizontal" | "laf_vertical" | "room_turbulent" | "room_unidirectional";
type Overall = "consistent" | "questions" | "not_assessable";
type CStatus = "shown_ok" | "shown_concern" | "not_assessable" | "not_filmed";
export interface ReviewRow { id: string; test_id: string; subject_key: string; file_id: string; study_type: Study; overall: Overall; disagreement: boolean; created_at: string }
interface Review extends ReviewRow {
  filename: string; task_number: string; test_code: string; test_name: string; subject_code: string; duration_s: number; frames_used: number; model: string;
  recorded_outcome: "pass" | "fail" | null; summary: string | null; created_by_name: string; guidance: string;
  segments: { from: number; to: number; location: string; observation: string; assessable: boolean; concern: boolean; frame_file_id?: string }[];
  checklist: { key: string; label: string; status: CStatus; evidence: string; note: string }[];
  technique: { key: string; label: string; ok: boolean | null; note: string }[];
  checks: { identity: { status: "match" | "mismatch" | "not_shown"; expected: string[]; read: { t: number; text: string; kind: string }[]; manufacturer_differs?: string[] };
    gauges: { t: number; text: string; pa: number; low: number | null; high: number | null; ok: boolean | null }[]; dates: { t: number; text: string }[] };
}
export const OV_TONE: Record<Overall, "ok" | "warn" | "danger"> = { consistent: "ok", questions: "warn", not_assessable: "danger" };
const C_TONE: Record<CStatus, "ok" | "danger" | "warn" | undefined> = { shown_ok: "ok", shown_concern: "danger", not_assessable: "warn", not_filmed: undefined };
const mmss = (t: number) => `${Math.floor(t / 60)}:${String(Math.round(t % 60)).padStart(2, "0")}`;
export const isVideo = (name: string | null | undefined) => /\.(mp4|mov|m4v|webm|avi|3gp)$/i.test(name ?? "");

export function guessStudy(role: string, name: string, unidirectional?: boolean): Study {
  if (role === "room") return unidirectional ? "room_unidirectional" : "room_turbulent";
  return /horizontal|cross.?flow/i.test(name) ? "laf_horizontal" : "laf_vertical";
}

export function VideoReviewDialog({ taskId, testId, subject, fileId, filename, initial, onClose, onDone }: {
  taskId: string; testId: string; subject: string; fileId: string; filename: string; initial: Study; onClose: () => void; onDone: (id: string) => void;
}) {
  const { t } = useI18n();
  const [study, setStudy] = useState<Study>(initial);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const run = async () => {
    setBusy(true); setErr(null);
    try { onDone((await post<Review>(`/api/tasks/${taskId}/qual-video-review`, { file_id: fileId, test_id: testId, subject, study_type: study })).id); }
    catch (e) { setErr(errorText(e, t)); setBusy(false); }
  };
  const room = initial.startsWith("room");
  return (
    <Dialog title={t("vr.title")} onClose={busy ? () => {} : onClose} footer={<>
      <Button onClick={onClose} disabled={busy}>{t("common.cancel")}</Button>
      <Button variant="primary" icon={<LuSparkles />} busy={busy} onClick={run}>{t("vr.run")}</Button></>}>
      {err && <Notice tone="danger">{err}</Notice>}
      <p className="small"><LuFilm aria-hidden /> {filename}</p>
      <div className="field"><span className="field-label">{t("vr.study")}</span>
        <div className="stack" style={{ gap: 6 }}>
          {(room ? ["room_turbulent", "room_unidirectional"] as Study[] : ["laf_vertical", "laf_horizontal"] as Study[]).map((s) => (
            <label key={s} className="row small" style={{ gap: 8, alignItems: "flex-start" }}>
              <input type="radio" name="vr-study" checked={study === s} onChange={() => setStudy(s)} />
              <span><strong>{t(`vr.s.${s}` as StringKey)}</strong><br /><span className="muted">{t(`vr.sh.${s}` as StringKey)}</span></span>
            </label>
          ))}
        </div></div>
      <p className="small muted">{busy ? t("vr.running") : t("vr.lead")}</p>
    </Dialog>
  );
}

export function VideoReviewSheet({ id, onClose }: { id: string; onClose: () => void }) {
  const { t, dateTime } = useI18n();
  const d = useLoad(() => get<Review>(`/api/video-reviews/${id}`), [id]);
  const r = d.data;
  const icon = (ok: boolean | null) => ok === true ? <LuCircleCheck className="text-ok" aria-hidden /> : ok === false ? <LuCircleX className="text-danger" aria-hidden /> : <LuCircleHelp className="subtle" aria-hidden />;
  return (
    <Sheet title={r ? `${t("vr.title")} · ${r.test_code} ${r.subject_code}` : t("vr.title")} onClose={onClose} wide footer={<Button onClick={onClose}>{t("common.close")}</Button>}>
      {d.error ? <LoadError error={d.error} onRetry={d.reload} /> : !r ? <div className="skeleton" style={{ width: "50%" }} /> : (
        <div className="stack" style={{ gap: 14 }}>
          <div className="row wrap" style={{ gap: 8 }}>
            <Badge tone={OV_TONE[r.overall]} dot>{t(`vr.o.${r.overall}` as StringKey)}</Badge>
            <span className="small muted">{t(`vr.s.${r.study_type}` as StringKey)} · {r.filename} · {mmss(Number(r.duration_s))} · {t("vr.frames", { n: r.frames_used })}</span>
          </div>
          {r.disagreement && <Notice tone="danger">{t("vr.disagree", { recorded: t(`qg.${r.recorded_outcome}` as StringKey) })}</Notice>}
          <Notice>{t("vr.advice")}</Notice>
          {r.summary && <p style={{ margin: 0 }}>{r.summary}</p>}

          <section>
            <h4 className="cm-vr-h">{t("vr.checklist")}</h4>
            <table className="table">
              <tbody>{r.checklist.map((c) => (
                <tr key={c.key}><td className="small">{c.label}{c.note && <div className="subtle">{c.note}</div>}</td>
                  <td className="nowrap"><Badge tone={C_TONE[c.status]}>{t(`vr.c.${c.status}` as StringKey)}</Badge></td>
                  <td className="small mono-id nowrap">{c.evidence}</td></tr>))}</tbody>
            </table>
          </section>

          <section>
            <h4 className="cm-vr-h">{t("vr.ownChecks")}</h4>
            <ul className="plain-list small" style={{ margin: 0 }}>
              <li>{icon(r.checks.identity.status === "match" ? true : r.checks.identity.status === "mismatch" ? false : null)} {t(`vr.id.${r.checks.identity.status}` as StringKey, { expected: r.checks.identity.expected.join(", ") })}
                {r.checks.identity.read.length > 0 && <div className="subtle">{t("vr.read")}: {r.checks.identity.read.map((x) => `“${x.text}” (${mmss(x.t)})`).join(" · ")}</div>}
                {r.checks.identity.manufacturer_differs && <div className="text-danger">{t("vr.mfr", { names: r.checks.identity.manufacturer_differs.join(", ") })}</div>}</li>
              {r.checks.gauges.map((g, i) => (
                <li key={i}>{icon(g.ok)} {t("vr.gauge", { text: g.text, pa: g.pa, at: mmss(g.t) })}
                  {g.ok != null && <span className="subtle"> · {t("vr.limits", { low: g.low ?? "—", high: g.high ?? "—" })}</span>}</li>))}
              <li>{icon(r.checks.dates.length ? null : false)} {r.checks.dates.length ? t("vr.dates", { d: r.checks.dates.map((x) => x.text).join(", ") }) : t("vr.noDate")}</li>
            </ul>
          </section>

          <section>
            <h4 className="cm-vr-h">{t("vr.timeline")}</h4>
            <div className="cm-vr-timeline">
              {r.segments.map((s, i) => (
                <div key={i} className={`cm-vr-seg ${s.concern ? "concern" : ""} ${s.assessable ? "" : "na"}`}>
                  {s.frame_file_id ? <a href={`/api/files/${r.file_id}/content#t=${Math.floor(s.from)}`} target="_blank" rel="noopener">
                    <img src={`/api/files/${s.frame_file_id}/content`} alt={`${mmss(s.from)} ${s.location}`} loading="lazy" /></a> : <div className="cm-vr-noimg" />}
                  <div className="small"><span className="mono-id">{mmss(s.from)}–{mmss(s.to)}</span> · <strong>{t(`vr.loc.${s.location}` as StringKey) || s.location}</strong>
                    {s.concern && <Badge tone="danger">{t("vr.concern")}</Badge>}{!s.assessable && <Badge tone="warn">{t("vr.c.not_assessable")}</Badge>}
                    <div>{s.observation}</div></div>
                </div>
              ))}
            </div>
          </section>

          <section>
            <h4 className="cm-vr-h">{t("vr.technique")}</h4>
            <ul className="plain-list small" style={{ margin: 0 }}>{r.technique.map((x) => <li key={x.key}>{icon(x.ok)} {x.label}{x.note && <span className="subtle"> · {x.note}</span>}</li>)}</ul>
            <p className="small muted">{t("vr.guidance")}: {r.guidance}</p>
          </section>
          <p className="small subtle">{t("vr.by", { name: r.created_by_name, at: dateTime(r.created_at), model: r.model })}</p>
        </div>
      )}
    </Sheet>
  );
}

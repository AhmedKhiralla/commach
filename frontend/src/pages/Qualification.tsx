// Qualification: protocol library and list, the protocol page with its test editor, and the rooms register.
import { useEffect, useState } from "react";
import { LuArrowLeft, LuBookOpen, LuDoorOpen, LuFilePlus2, LuPencil, LuPlus, LuSave, LuSignature, LuTrash2, LuWind } from "react-icons/lu";
import type { QParam, QTest } from "../components/QualGrid";
import { Badge, Button, Dialog, Empty, LoadError, LoadingRows, Notice, PageHead, SelectField, Sheet, Switch, TextField, errorText, useLoad, useToast } from "../components/ui";
import { SignDialog, useDay, useEvery } from "../components/work";
import { get, patch, post, put } from "../lib/api";
import { useI18n } from "../lib/i18n";
import { Link, navigate } from "../lib/router";
import type { StringKey } from "../lib/strings";

const LEVELS = ["system", "room", "filter", "equipment", "point"] as const;
const GRADES = ["A", "B", "C", "D", "CNC", "none"] as const;
const SYSTEM_TYPES = ["hvac", "laf", "compressed_air", "nitrogen", "gas", "pure_steam", "mapping", "other"] as const;
type Unit = "day" | "week" | "month" | "year";

interface ProtocolRow { id: string; code: string; version: number; title: string; status: string; system_type: string | null; item_count: number;
  schedule_count: number; suggested_interval_value: number | null; suggested_interval_unit: Unit | null; method_ref: string | null }
interface Protocol extends ProtocolRow { title_ar: string | null; description: string | null; tests: QTest[]; can_edit: boolean; can_approve: boolean;
  versions: { id: string; version: number; status: string; approved_at: string | null }[]; approved_by_name: string | null; approved_at: string | null }

// ================================================================== list and library
export function Protocols() {
  const { t, lang } = useI18n();
  const every = useEvery();
  const toast = useToast();
  const list = useLoad(() => get<{ items: ProtocolRow[]; can_edit: boolean }>("/api/templates?kind=qualification&all=1"), []);
  const lib = useLoad(() => get<{ items: { code: string; title: string; title_ar: string; system_type: string; method_ref: string; tests: number; exists: boolean;
    interval: { value: number; unit: Unit } }[]; can_edit: boolean }>("/api/qual/library"), []);
  const [pick, setPick] = useState<string[]>([]);
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const add = async () => {
    setBusy(true);
    try {
      const out = await post<{ created: { id: string }[] }>("/api/qual/library", { codes: pick });
      toast(t("qp.added", { n: out.created.length })); setOpen(false); setPick([]); list.reload(); lib.reload();
    } catch (e) { toast(errorText(e, t)); } finally { setBusy(false); }
  };
  const latest = Object.values((list.data?.items ?? []).reduce<Record<string, ProtocolRow>>((m, x) => {
    if (!m[x.code] || x.version > m[x.code].version) m[x.code] = x; return m; }, {}));
  return (
    <>
      <Link to="/qualification" className="back-link"><LuArrowLeft className="flip-rtl" aria-hidden /> {t("qlw.title")}</Link>
      <PageHead title={t("qp.title")} lead={t("qp.lead")} actions={lib.data?.can_edit && <Button variant="primary" icon={<LuBookOpen />} onClick={() => setOpen(true)}>{t("qp.library")}</Button>} />
      <div className="panel">
        {list.error ? <LoadError error={list.error} onRetry={list.reload} /> : list.data && !latest.length ? (
          <Empty icon={<LuWind />} title={t("qp.empty")} body={t("qp.emptyBody")}
            action={lib.data?.can_edit ? <Button variant="primary" icon={<LuBookOpen />} onClick={() => setOpen(true)}>{t("qp.library")}</Button> : undefined} />
        ) : (
          <div className="table-wrap"><table className="table">
            <thead><tr><th>{t("tpl.code")}</th><th>{t("tpl.titleField")}</th><th>{t("qp.system_type")}</th><th>{t("qp.interval")}</th><th>{t("cw.col.state")}</th></tr></thead>
            {!list.data ? <LoadingRows rows={4} cols={5} /> : (
              <tbody>{latest.sort((a, b) => a.code.localeCompare(b.code)).map((x) => (
                <tr key={x.id}>
                  <td className="nowrap"><Link to={`/qualification/protocols/${x.id}`} className="mono-id cell-main">{x.code}</Link> <span className="small subtle">v{x.version}</span></td>
                  <td>{x.title}<div className="small subtle">{t("qp.tests", { n: x.item_count })} · {t("tpl.inUse", { n: x.schedule_count })}</div></td>
                  <td className="small">{x.system_type ? t(`qp.st.${x.system_type}` as StringKey) : "—"}</td>
                  <td className="small nowrap">{x.suggested_interval_value && x.suggested_interval_unit ? every(x.suggested_interval_value, x.suggested_interval_unit) : "—"}</td>
                  <td><Badge tone={x.status === "approved" ? "ok" : x.status === "draft" ? "warn" : undefined} dot>{t(`tpl.status.${x.status}` as StringKey)}</Badge></td>
                </tr>))}</tbody>
            )}
          </table></div>
        )}
      </div>
      {open && lib.data && (
        <Dialog title={t("qp.library")} onClose={() => setOpen(false)} footer={<>
          <Button onClick={() => setOpen(false)}>{t("common.cancel")}</Button>
          <Button variant="primary" busy={busy} disabled={!pick.length} onClick={add}>{t("qp.add")}</Button></>}>
          <p className="small muted">{t("qp.libraryLead")}</p>
          <ul className="plain-list stack" style={{ gap: 10 }}>
            {lib.data.items.map((p) => (
              <li key={p.code}><label className="row" style={{ gap: 10, alignItems: "flex-start" }}>
                <input type="checkbox" disabled={p.exists} checked={p.exists || pick.includes(p.code)}
                  onChange={(e) => setPick(e.target.checked ? [...pick, p.code] : pick.filter((c) => c !== p.code))} />
                <span><strong>{lang === "ar" ? p.title_ar : p.title}</strong> {p.exists && <Badge>{t("qp.exists")}</Badge>}
                  <div className="small muted">{t(`qp.st.${p.system_type}` as StringKey)} · {t("qp.tests", { n: p.tests })} · {every(p.interval.value, p.interval.unit)}</div>
                  <div className="small subtle">{p.method_ref}</div></span>
              </label></li>
            ))}
          </ul>
        </Dialog>
      )}
    </>
  );
}

// ================================================================== criteria text
export function useCriteriaText() {
  const { t, qty } = useI18n();
  return (x: QTest, p: QParam) => {
    const c = p.criteria ?? {};
    const u = p.unit ? ` ${p.unit}` : "";
    const rng = (lo?: number | null, hi?: number | null) => lo != null && hi != null ? `${qty(lo, 6)} – ${qty(hi, 6)}${u}` : lo != null ? `≥ ${qty(lo, 6)}${u}`
      : hi != null ? `≤ ${qty(hi, 6)}${u}` : t("qg.noLimit");
    switch (c.mode) {
      case "fixed": return rng(c.low, c.high);
      case "grade": return Object.entries(c.by_grade ?? {}).map(([g, v]) => `${g}: ${v.low == null && v.high == null ? "—" : rng(v.low, v.high)}`).join(" · ");
      case "room": return `${t("qp.c.room")}: ${c.low_field ? t(`qp.field.${c.low_field.startsWith("temp") ? "temp" : c.low_field.startsWith("rh") ? "rh" : c.low_field === "dp_min" ? "dp" : c.low_field}` as StringKey) : ""}`;
      case "asset_range": return t("qp.c.asset");
      case "pct_of": return c.minus === c.plus ? t("qp.c.pctSym", { pct: c.plus ?? 0, ref: x.parameters.find((q) => q.key === c.ref)?.name ?? c.ref ?? "" }) : t("qp.c.pct", { minus: c.minus ?? 0, plus: c.plus ?? 0, ref: x.parameters.find((q) => q.key === c.ref)?.name ?? c.ref ?? "" });
      default: return t("qg.noLimit");
    }
  };
}

// ================================================================== protocol page
export function ProtocolPage({ id }: { id: string }) {
  const { t, lang } = useI18n();
  const day = useDay();
  const toast = useToast();
  const every = useEvery();
  const crit = useCriteriaText();
  const { data: p, error, reload, setData } = useLoad(() => get<Protocol>(`/api/templates/${id}`), [id]);
  const [tests, setTests] = useState<QTest[]>([]);
  const [dirty, setDirty] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [editing, setEditing] = useState<number | "new" | null>(null);
  const [signing, setSigning] = useState(false);
  const [head, setHead] = useState<{ title: string; method_ref: string; system_type: string; iv: string; iu: Unit } | null>(null);
  useEffect(() => { if (p) { setTests(p.tests.map((x) => ({ ...x, parameters: x.parameters.map((q) => ({ ...q, criteria: { ...q.criteria } })) }))); setDirty(false);
    setHead({ title: p.title, method_ref: p.method_ref ?? "", system_type: p.system_type ?? "other", iv: String(p.suggested_interval_value ?? ""), iu: p.suggested_interval_unit ?? "month" }); } }, [p]);
  if (error) return <div className="panel"><LoadError error={error} onRetry={reload} /></div>;
  if (!p || !head) return <div className="panel"><div className="panel-body"><div className="skeleton" style={{ width: "40%" }} /></div></div>;
  const edit = p.can_edit;
  const save = async () => {
    setBusy("save"); setErr(null);
    try {
      await patch(`/api/templates/${p.id}`, { title: head.title.trim(), method_ref: head.method_ref.trim() || null,
        suggested_interval_value: head.iv ? Number(head.iv) : null, suggested_interval_unit: head.iv ? head.iu : null });
      const out = await put<Protocol>(`/api/templates/${p.id}/tests`, { system_type: head.system_type,
        tests: tests.map(({ id: _i, seq: _s, ...rest }) => rest) });
      setData(out); toast(t("qp.saved"));
    } catch (e) { setErr(errorText(e, t)); throw e; } finally { setBusy(null); }
  };
  const newVersion = async () => {
    setBusy("nv");
    try { const out = await post<Protocol>(`/api/templates/${p.id}/new-version`, {}); navigate(`/qualification/protocols/${out.id}`); }
    catch (e) { setErr(errorText(e, t)); } finally { setBusy(null); }
  };
  const byLevel = LEVELS.map((l) => ({ l, items: tests.map((x, i) => ({ x, i })).filter(({ x }) => x.level === l) })).filter((g) => g.items.length);
  return (
    <>
      <Link to="/qualification/protocols" className="back-link"><LuArrowLeft className="flip-rtl" aria-hidden /> {t("qp.title")}</Link>
      <div className="page-head">
        <div className="titles">
          <div className="row wrap" style={{ gap: 8 }}><span className="mono-id cm-code">{p.code} v{p.version}</span>
            <Badge tone={p.status === "approved" ? "ok" : p.status === "draft" ? "warn" : undefined} dot>{t(`tpl.status.${p.status}` as StringKey)}</Badge>
            {p.system_type && <Badge>{t(`qp.st.${p.system_type}` as StringKey)}</Badge>}</div>
          <h1>{lang === "ar" && p.title_ar ? p.title_ar : p.title}</h1>
          <p className="small muted">{p.method_ref}{p.suggested_interval_value && p.suggested_interval_unit ? ` · ${every(p.suggested_interval_value, p.suggested_interval_unit)}` : ""}
            {p.approved_by_name ? ` · ${t("tpl.approvedBy", { name: p.approved_by_name, date: p.approved_at ? day(p.approved_at.slice(0, 10)) : "" })}` : ""}</p>
        </div>
        <div className="actions row wrap">
          {edit && <Button icon={<LuPlus />} onClick={() => setEditing("new")}>{t("qp.addTest")}</Button>}
          {edit && <Button icon={<LuSave />} busy={busy === "save"} onClick={() => save().catch(() => {})}>{t("qp.saveTests")}</Button>}
          {p.can_approve && <Button variant="primary" icon={<LuSignature />} disabled={dirty} onClick={() => setSigning(true)}>{t("qp.approve")}</Button>}
          {p.status === "approved" && <Button icon={<LuFilePlus2 />} busy={busy === "nv"} onClick={newVersion}>{t("qp.newVersion")}</Button>}
        </div>
      </div>
      {err && <Notice tone="danger">{err}</Notice>}
      {p.description && <p className="muted">{p.description}</p>}
      {edit && (
        <section className="panel"><div className="panel-body grid-3">
          <TextField label={t("tpl.titleField")} value={head.title} onChange={(v) => { setHead({ ...head, title: v }); setDirty(true); }} maxLength={200} />
          <TextField label={t("qp.f.method_ref")} value={head.method_ref} onChange={(v) => { setHead({ ...head, method_ref: v }); setDirty(true); }} maxLength={300} />
          <SelectField label={t("qp.system_type")} value={head.system_type} onChange={(v) => { setHead({ ...head, system_type: v }); setDirty(true); }}
            options={SYSTEM_TYPES.map((s) => ({ value: s, label: t(`qp.st.${s}` as StringKey) }))} />
          <div className="field"><span className="field-label">{t("qp.interval")}</span>
            <div className="row" style={{ gap: 6 }}>
              <input className="input" type="number" min={1} style={{ maxWidth: 90 }} aria-label={t("qp.interval")} value={head.iv} onChange={(e) => { setHead({ ...head, iv: e.target.value }); setDirty(true); }} />
              <select className="select" aria-label={t("qp.interval")} value={head.iu} onChange={(e) => { setHead({ ...head, iu: e.target.value as Unit }); setDirty(true); }}>
                {(["week", "month", "year"] as const).map((u) => <option key={u} value={u}>{t(`unit.${u}` as StringKey)}</option>)}</select>
            </div></div>
        </div></section>
      )}
      {byLevel.map(({ l, items }) => (
        <section key={l} className="panel">
          <div className="panel-head"><h3>{t(`qg.level.${l}` as StringKey)}</h3><span className="small muted">{items.length}</span></div>
          <div className="table-wrap"><table className="table">
            <thead><tr><th>{t("qp.col.code")}</th><th>{t("qp.col.test")}</th><th>{t("qp.col.applies")}</th><th>{t("qp.col.locations")}</th><th>{t("qp.col.criteria")}</th>{edit && <th />}</tr></thead>
            <tbody>{items.map(({ x, i }) => (
              <tr key={i}>
                <td className="mono-id small nowrap">{x.code}</td>
                <td><div className="cell-main">{lang === "ar" && x.name_ar ? x.name_ar : x.name}</div>
                  <div className="small subtle">{[x.state ? t(`qg.state.${x.state}` as StringKey) : null, x.required ? null : t("qg.optional"), x.method_ref].filter(Boolean).join(" · ")}</div></td>
                <td className="small">{x.grades.length ? x.grades.map((g) => (g === "none" ? t("qg.gradeNone") : g)).join(", ") : "—"}{x.unidirectional_only ? ` · ${t("qg.unidirectional")}` : ""}</td>
                <td className="small">{t(`qp.loc.${x.locations}` as StringKey)}{x.locations === "fixed" ? `: ${x.n_locations}` : ""}</td>
                <td className="small">{x.result_type === "values" ? x.parameters.map((q) => <div key={q.key}><strong>{q.name}</strong> {crit(x, q)}</div>)
                  : x.result_type === "visual" ? t("qp.c.visual", { ev: t(`qp.ev.${x.evidence}` as StringKey).toLowerCase() }) : t("qp.c.passfail")}</td>
                {edit && <td className="nowrap"><Button size="sm" variant="ghost" iconOnly aria-label={t("qp.editTest")} icon={<LuPencil />} onClick={() => setEditing(i)} />
                  <Button size="sm" variant="ghost" iconOnly aria-label={t("qp.deleteTest")} icon={<LuTrash2 />} onClick={() => { setTests(tests.filter((_, j) => j !== i)); setDirty(true); }} /></td>}
              </tr>))}</tbody>
          </table></div>
        </section>
      ))}
      {editing !== null && <TestEditor test={editing === "new" ? null : tests[editing]} onClose={() => setEditing(null)}
        onDone={(x) => { setTests(editing === "new" ? [...tests, x] : tests.map((y, j) => (j === editing ? x : y))); setDirty(true); setEditing(null); }} />}
      {signing && <SignDialog title={`${t("qp.approve")} · ${p.code} v${p.version}`} meaning="template_approved" onClose={() => setSigning(false)}
        onSign={async (v) => { setData(await post<Protocol>(`/api/templates/${p.id}/approve`, { ...v, reason: v.reason || null })); }} />}
    </>
  );
}

// ================================================================== test editor
function TestEditor({ test, onClose, onDone }: { test: QTest | null; onClose: () => void; onDone: (x: QTest) => void }) {
  const { t } = useI18n();
  const [x, setX] = useState<QTest>(test ?? { id: "", seq: 0, code: "", name: "", name_ar: null, level: "room", state: null, grades: [], unidirectional_only: false,
    locations: "one", n_locations: null, result_type: "values", parameters: [{ key: "v", name: "", unit: null, criteria: { mode: "fixed" } }], evidence: "none",
    method_ref: null, required: true, notes: null });
  const [err, setErr] = useState<string | null>(null);
  const set = (p: Partial<QTest>) => setX({ ...x, ...p });
  const setP = (i: number, p: Partial<QParam>) => set({ parameters: x.parameters.map((q, j) => (j === i ? { ...q, ...p } : q)) });
  const setC = (i: number, c: Partial<QParam["criteria"]>) => setP(i, { criteria: { ...x.parameters[i].criteria, ...c } });
  const num = (v: string) => (v.trim() === "" || Number.isNaN(Number(v)) ? undefined : Number(v));
  const done = () => {
    if (!/^[A-Za-z0-9][A-Za-z0-9._-]{0,19}$/.test(x.code)) { setErr(t("qp.f.code")); return; }
    if (!x.name.trim()) { setErr(t("qp.f.name")); return; }
    if (x.result_type === "values" && (!x.parameters.length || x.parameters.some((q) => !q.name.trim() || !/^[a-z][a-z0-9_]{0,19}$/.test(q.key)))) { setErr(t("qp.params")); return; }
    onDone(x);
  };
  return (
    <Sheet wide title={test ? t("qp.editTest") : t("qp.addTest")} onClose={onClose} onSubmit={done}
      footer={<><Button onClick={onClose}>{t("common.cancel")}</Button><Button variant="primary" type="submit">{t("common.save")}</Button></>}>
      {err && <Notice tone="danger">{err}</Notice>}
      <div className="grid-3">
        <TextField label={t("qp.f.code")} value={x.code} onChange={(v) => set({ code: v.toUpperCase() })} maxLength={20} />
        <TextField label={t("qp.f.name")} value={x.name} onChange={(v) => set({ name: v })} maxLength={200} />
        <TextField label={t("qp.f.name_ar")} value={x.name_ar ?? ""} onChange={(v) => set({ name_ar: v || null })} maxLength={200} dir="rtl" />
        <SelectField label={t("qp.f.level")} value={x.level} onChange={(v) => set({ level: v as QTest["level"], locations: v !== "room" && x.locations === "iso14644" ? "one" : x.locations })}
          options={LEVELS.map((l) => ({ value: l, label: t(`qg.level.${l}` as StringKey) }))} />
        <SelectField label={t("qp.f.state")} value={x.state ?? ""} onChange={(v) => set({ state: (v || null) as QTest["state"] })}
          options={[{ value: "", label: t("qp.f.stateNone") }, { value: "at_rest", label: t("qg.state.at_rest") }, { value: "in_operation", label: t("qg.state.in_operation") }]} />
        <SelectField label={t("qp.f.result_type")} value={x.result_type} onChange={(v) => set({ result_type: v as QTest["result_type"], evidence: v === "visual" ? "required" : x.evidence })}
          options={(["values", "passfail", "visual"] as const).map((r) => ({ value: r, label: t(`qp.rt.${r}` as StringKey) }))} />
        <SelectField label={t("qp.f.locations")} value={x.locations} onChange={(v) => set({ locations: v as QTest["locations"] })}
          options={(["one", "fixed", "iso14644", "free"] as const).filter((l) => l !== "iso14644" || x.level === "room").map((l) => ({ value: l, label: t(`qp.loc.${l}` as StringKey) }))} />
        {x.locations === "fixed" && <TextField label={t("qp.f.n")} type="number" value={String(x.n_locations ?? "")} onChange={(v) => set({ n_locations: num(v) ?? null })} />}
        <SelectField label={t("qp.f.evidence")} value={x.evidence} onChange={(v) => set({ evidence: v as QTest["evidence"] })}
          options={(["none", "optional", "required"] as const).map((e) => ({ value: e, label: t(`qp.ev.${e}` as StringKey) }))} />
        <TextField label={t("qp.f.method_ref")} value={x.method_ref ?? ""} onChange={(v) => set({ method_ref: v || null })} maxLength={300} />
      </div>
      {(x.level === "room" || x.level === "filter") && (
        <div className="field" style={{ marginTop: 12 }}><span className="field-label">{t("qp.f.grades")}</span>
          <div className="row wrap" style={{ gap: 12 }}>{GRADES.map((g) => (
            <label key={g} className="row small" style={{ gap: 6 }}><input type="checkbox" checked={x.grades.includes(g)}
              onChange={(e) => set({ grades: e.target.checked ? [...x.grades, g] : x.grades.filter((y) => y !== g) })} />{g === "none" ? t("qg.gradeNone") : g}</label>))}
            <label className="row small" style={{ gap: 6 }}><input type="checkbox" checked={x.unidirectional_only} onChange={(e) => set({ unidirectional_only: e.target.checked })} />{t("qp.f.uni")}</label>
          </div></div>
      )}
      <div style={{ marginTop: 12 }}><Switch checked={x.required} onChange={(v) => set({ required: v })} label={t("qp.f.required")} /></div>
      <div className="field" style={{ marginTop: 12 }}><label htmlFor="qt-notes">{t("qp.f.notes")}</label>
        <textarea id="qt-notes" className="textarea" rows={2} value={x.notes ?? ""} maxLength={2000} onChange={(e) => set({ notes: e.target.value || null })} /></div>
      {x.result_type === "values" && (
        <div className="stack" style={{ marginTop: 16 }}>
          <div className="row"><strong>{t("qp.params")}</strong><span className="spacer" />
            <Button size="sm" icon={<LuPlus />} onClick={() => set({ parameters: [...x.parameters, { key: `p${x.parameters.length + 1}`, name: "", unit: null, criteria: { mode: "fixed" } }] })}>{t("qp.addParam")}</Button></div>
          {x.parameters.map((q, i) => (
            <div key={i} className="cm-qp-param">
              <div className="grid-4">
                <TextField label={t("qp.p.key")} value={q.key} onChange={(v) => setP(i, { key: v.toLowerCase() })} maxLength={20} dir="ltr" />
                <TextField label={t("qp.p.name")} value={q.name} onChange={(v) => setP(i, { name: v })} maxLength={80} />
                <TextField label={t("qp.p.unit")} value={q.unit ?? ""} onChange={(v) => setP(i, { unit: v || null })} maxLength={20} dir="ltr" />
                <SelectField label={t("qp.p.mode")} value={q.criteria.mode ?? ""} onChange={(v) => setP(i, { criteria: { mode: v || undefined } })}
                  options={[{ value: "", label: t("qp.mode.none") }, ...(["fixed", "grade", "room", "asset_range", "pct_of"] as const).map((m) => ({ value: m, label: t(`qp.mode.${m}` as StringKey) }))]} />
              </div>
              {q.criteria.mode === "fixed" && <div className="grid-4">
                <TextField label={t("qp.low")} inputMode="decimal" dir="ltr" value={q.criteria.low == null ? "" : String(q.criteria.low)} onChange={(v) => setC(i, { low: num(v) })} />
                <TextField label={t("qp.high")} inputMode="decimal" dir="ltr" value={q.criteria.high == null ? "" : String(q.criteria.high)} onChange={(v) => setC(i, { high: num(v) })} /></div>}
              {q.criteria.mode === "grade" && <div className="cm-qp-grades">{(["A", "B", "C", "D", "CNC"] as const).map((g) => (
                <div key={g} className="row small" style={{ gap: 6 }}><strong style={{ width: 36 }}>{g}</strong>
                  <input className="input cell-input" inputMode="decimal" dir="ltr" aria-label={`${g} ${t("qp.low")}`} placeholder={t("qp.low")}
                    value={q.criteria.by_grade?.[g]?.low ?? ""} onChange={(e) => setC(i, { by_grade: { ...q.criteria.by_grade, [g]: { ...q.criteria.by_grade?.[g], low: num(e.target.value) } } })} />
                  <input className="input cell-input" inputMode="decimal" dir="ltr" aria-label={`${g} ${t("qp.high")}`} placeholder={t("qp.high")}
                    value={q.criteria.by_grade?.[g]?.high ?? ""} onChange={(e) => setC(i, { by_grade: { ...q.criteria.by_grade, [g]: { ...q.criteria.by_grade?.[g], high: num(e.target.value) } } })} />
                </div>))}</div>}
              {q.criteria.mode === "room" && <SelectField label={t("qp.p.mode")} value={q.criteria.low_field ?? ""}
                onChange={(v) => setC(i, v === "temp_low" ? { low_field: "temp_low", high_field: "temp_high" } : v === "rh_low" ? { low_field: "rh_low", high_field: "rh_high" }
                  : v === "dp_min" ? { low_field: "dp_min", high_field: "dp_max" } : { low_field: v, high_field: undefined })}
                options={[{ value: "design_ach", label: t("qp.field.design_ach") }, { value: "dp_min", label: t("qp.field.dp") }, { value: "design_dp_pa", label: t("qp.field.design_dp_pa") },
                  { value: "temp_low", label: t("qp.field.temp") }, { value: "rh_low", label: t("qp.field.rh") }]} />}
              {q.criteria.mode === "pct_of" && <div className="grid-4">
                <SelectField label={t("qp.ref")} value={q.criteria.ref ?? ""} onChange={(v) => setC(i, { ref: v })}
                  options={[{ value: "", label: "—" }, ...x.parameters.filter((_, j) => j !== i).map((r) => ({ value: r.key, label: r.name || r.key }))]} />
                <TextField label="− %" inputMode="decimal" value={String(q.criteria.minus ?? "")} onChange={(v) => setC(i, { minus: num(v) })} />
                <TextField label="+ %" inputMode="decimal" value={String(q.criteria.plus ?? "")} onChange={(v) => setC(i, { plus: num(v) })} /></div>}
              <Button size="sm" variant="ghost" icon={<LuTrash2 />} onClick={() => set({ parameters: x.parameters.filter((_, j) => j !== i) })}>{t("common.delete")}</Button>
            </div>
          ))}
        </div>
      )}
    </Sheet>
  );
}

// ================================================================== rooms
interface RoomRow { id: string; code: string; name_en: string; name_ar: string | null; grade: string | null; site_id: string; site_code: string;
  area_m2: number | null; unidirectional: boolean | null; design_ach: number | null; design_dp_pa: number | null; dp_min: number | null; dp_max: number | null; temp_low: number | null; temp_high: number | null;
  rh_low: number | null; rh_high: number | null; served_by: string | null; served_code: string | null; filters: number; iso_locations: number | null }

export function Rooms() {
  const { t, lang, qty } = useI18n();
  const list = useLoad(() => get<{ items: RoomRow[]; systems: { id: string; code: string; name_en: string; site_id: string }[]; can_edit: boolean }>("/api/rooms"), []);
  const [open, setOpen] = useState<RoomRow | null>(null);
  const f = (v: number | null, u = "") => (v == null ? "" : `${qty(v, 2)}${u}`);
  return (
    <>
      <Link to="/qualification" className="back-link"><LuArrowLeft className="flip-rtl" aria-hidden /> {t("qlw.title")}</Link>
      <PageHead title={t("rm.title")} lead={t("rm.lead")} actions={<Link to="/qualification/map" className="btn">{t("sm.title")}</Link>} />
      <div className="panel">
        {list.error ? <LoadError error={list.error} onRetry={list.reload} /> : list.data && !list.data.items.length ? (
          <Empty icon={<LuDoorOpen />} title={t("rm.empty")} body={t("rm.emptyBody")} />
        ) : (
          <div className="table-wrap"><table className="table">
            <thead><tr><th>{t("rm.col.room")}</th><th>{t("rm.col.grade")}</th><th>{t("rm.col.ahu")}</th><th className="num">{t("rm.col.area")}</th>
              <th className="num">{t("rm.col.iso")}</th><th>{t("rm.col.design")}</th><th className="num">{t("rm.col.filters")}</th>{list.data?.can_edit && <th />}</tr></thead>
            {!list.data ? <LoadingRows rows={6} cols={7} /> : (
              <tbody>{list.data.items.map((r) => (
                <tr key={r.id}>
                  <td><span className="mono-id cell-main">{r.code}</span><div className="small subtle">{lang === "ar" && r.name_ar ? r.name_ar : r.name_en} · {r.site_code}</div></td>
                  <td>{r.grade && r.grade !== "none" ? <Badge tone={r.grade === "A" || r.grade === "B" ? "brand" : undefined}>{r.grade}</Badge> : <span className="subtle">—</span>}
                    {r.unidirectional && <div className="small subtle">{t("qg.unidirectional")}</div>}</td>
                  <td className="mono-id small">{r.served_code ?? <span className="subtle">—</span>}</td>
                  <td className="num small">{f(r.area_m2, " m²") || "—"}</td>
                  <td className="num small">{r.iso_locations ?? "—"}</td>
                  <td className="small">{[r.design_ach != null ? `${f(r.design_ach)} ACH` : null, r.design_dp_pa != null ? `${f(r.design_dp_pa)} Pa${r.dp_min != null || r.dp_max != null ? ` (${f(r.dp_min)}–${f(r.dp_max)})` : ""}` : null,
                    r.temp_low != null || r.temp_high != null ? `${f(r.temp_low)}–${f(r.temp_high)} °C` : null,
                    r.rh_low != null || r.rh_high != null ? `${f(r.rh_low)}–${f(r.rh_high)} %RH` : null].filter(Boolean).join(" · ") || "—"}</td>
                  <td className="num small">{r.filters || "—"}</td>
                  {list.data!.can_edit && <td><Button size="sm" icon={<LuPencil />} onClick={() => setOpen(r)}>{t("rm.edit")}</Button></td>}
                </tr>))}</tbody>
            )}
          </table></div>
        )}
      </div>
      {open && list.data && <RoomEditor room={open} systems={list.data.systems.filter((s) => s.site_id === open.site_id)} onClose={() => setOpen(null)}
        onSaved={() => { setOpen(null); list.reload(); }} />}
    </>
  );
}

function RoomEditor({ room, systems, onClose, onSaved }: { room: RoomRow; systems: { id: string; code: string; name_en: string }[]; onClose: () => void; onSaved: () => void }) {
  const { t } = useI18n();
  const toast = useToast();
  const full = useLoad(() => get<{ spec: Record<string, unknown>; location: { cleanroom_grade: string | null }; iso_locations: number | null; max_interval_months: number | null }>(`/api/locations/${room.id}/room`), [room.id]);
  const [v, setV] = useState<Record<string, string | boolean> | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    if (!full.data) return;
    const s = full.data.spec;
    const str = (k: string) => (s[k] == null ? "" : String(s[k]));
    setV({ grade: full.data.location.cleanroom_grade ?? "none", area_m2: str("area_m2"), volume_m3: str("volume_m3"), unidirectional: !!s.unidirectional,
      design_ach: str("design_ach"), design_dp_pa: str("design_dp_pa"), dp_min: str("dp_min"), dp_max: str("dp_max"), alt_code: str("alt_code"), dp_reference: str("dp_reference"), temp_low: str("temp_low"), temp_high: str("temp_high"),
      rh_low: str("rh_low"), rh_high: str("rh_high"), served_by: str("served_by"), iso_class_rest: str("iso_class_rest"), iso_class_op: str("iso_class_op"), reason: "" });
  }, [full.data]);
  if (!v) return null;
  const n = (k: string) => (String(v[k]).trim() === "" ? null : Number(String(v[k]).replace(",", ".")));
  const area = n("area_m2");
  const iso = area ? isoLocations(area) : null;
  const save = async () => {
    setBusy(true); setErr(null);
    try {
      await put(`/api/locations/${room.id}/room`, { grade: v.grade, area_m2: n("area_m2"), volume_m3: n("volume_m3"), unidirectional: v.unidirectional,
        design_ach: n("design_ach"), design_dp_pa: n("design_dp_pa"), dp_min: n("dp_min"), dp_max: n("dp_max"), alt_code: String(v.alt_code).trim() || null, dp_reference: String(v.dp_reference).trim() || null, temp_low: n("temp_low"),
        temp_high: n("temp_high"), rh_low: n("rh_low"), rh_high: n("rh_high"), served_by: v.served_by || null, iso_class_rest: n("iso_class_rest"),
        iso_class_op: n("iso_class_op"), reason: String(v.reason).trim() || null });
      toast(t("rm.saved")); onSaved();
    } catch (e) { setErr(errorText(e, t)); } finally { setBusy(false); }
  };
  const tf = (k: string, label: StringKey) => <TextField label={t(label)} inputMode="decimal" dir="ltr" value={String(v[k])} onChange={(x) => setV({ ...v, [k]: x })} />;
  const max = { A: 6, B: 6, C: 12, D: 12 }[String(v.grade)] as number | undefined;
  return (
    <Sheet title={`${t("rm.edit")} · ${room.code}`} lead={room.name_en} onClose={onClose} onSubmit={save}
      footer={<><Button onClick={onClose}>{t("common.cancel")}</Button><Button variant="primary" type="submit" busy={busy}>{t("common.save")}</Button></>}>
      {err && <Notice tone="danger">{err}</Notice>}
      <div className="grid-2">
        <SelectField label={t("rm.f.grade")} value={String(v.grade)} onChange={(x) => setV({ ...v, grade: x })}
          options={GRADES.map((g) => ({ value: g, label: g === "none" ? t("qg.gradeNone") : g === "CNC" ? "CNC" : `${t("qg.grade", { g })}` }))} />
        <SelectField label={t("rm.f.ahu")} value={String(v.served_by)} onChange={(x) => setV({ ...v, served_by: x })}
          options={[{ value: "", label: "—" }, ...systems.map((s) => ({ value: s.id, label: `${s.code} · ${s.name_en}` }))]} />
        <TextField label={t("rm.f.altCode")} hint={t("rm.f.altCodeHint")} value={String(v.alt_code)} onChange={(x) => setV({ ...v, alt_code: x })} maxLength={60} dir="ltr" />
        <span />
        {tf("area_m2", "rm.f.area")}{tf("volume_m3", "rm.f.volume")}
        {tf("design_ach", "rm.f.ach")}{tf("design_dp_pa", "rm.f.dp")}
        {tf("dp_min", "rm.f.dpMin")}{tf("dp_max", "rm.f.dpMax")}
        <TextField label={t("rm.f.dpRef")} value={String(v.dp_reference)} onChange={(x) => setV({ ...v, dp_reference: x })} maxLength={100} />
        <span />
        {tf("temp_low", "rm.f.tLow")}{tf("temp_high", "rm.f.tHigh")}{tf("rh_low", "rm.f.rhLow")}{tf("rh_high", "rm.f.rhHigh")}
        {tf("iso_class_rest", "rm.f.isoRest")}{tf("iso_class_op", "rm.f.isoOp")}
      </div>
      <div style={{ marginTop: 12 }}><Switch checked={!!v.unidirectional} onChange={(x) => setV({ ...v, unidirectional: x })} label={t("rm.f.uni")} /></div>
      {iso && <p className="small muted">{t("rm.isoHint", { n: iso })}</p>}
      {max && <p className="small muted">{t("rm.maxInterval", { n: max })}</p>}
      <TextField label={t("rm.f.reason")} value={String(v.reason)} onChange={(x) => setV({ ...v, reason: x })} maxLength={500} />
    </Sheet>
  );
}

// ISO 14644-1:2015 Table A.1 (as on the server, for the hint while typing).
const ISO = [[2, 1], [4, 2], [6, 3], [8, 4], [10, 5], [24, 6], [28, 7], [32, 8], [36, 9], [52, 10], [56, 11], [64, 12], [68, 13], [72, 14], [76, 15], [104, 16],
  [108, 17], [116, 18], [148, 19], [156, 20], [192, 21], [232, 22], [276, 23], [352, 24], [436, 25], [636, 26], [1000, 27]];
function isoLocations(a: number) {
  for (const [lim, n] of ISO) if (a <= lim) return n;
  return Math.ceil((27 * a) / 1000);
}

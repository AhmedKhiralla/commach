// System map: drag rooms onto the AHU that serves them, filters onto rooms or LAF units, points of use onto their
// system. Moves are staged, then saved together with one reason. Every card also has a "Move to" menu (keyboard, phone).
import { useEffect, useMemo, useState, type ReactNode } from "react";

type DragEvent = { preventDefault: () => void; stopPropagation: () => void };
import { LuArrowLeft, LuDoorOpen, LuFan, LuFilter, LuGripVertical, LuPlug, LuPlus, LuRotateCcw, LuSave, LuServer, LuWind } from "react-icons/lu";
import { Badge, Button, Dialog, LoadError, Notice, PageHead, TextField, errorText, useLoad, useToast } from "../components/ui";
import { get, post } from "../lib/api";
import { useI18n } from "../lib/i18n";
import { Link } from "../lib/router";
import { useSession } from "../lib/session";

type Role = "system" | "room" | "filter" | "equipment" | "point";
interface MAsset { id: string; code: string; name_en: string; name_ar: string | null; parent_id: string | null; location_id: string | null;
  role: Role; class_code: string; location_code: string | null; qualification_required: boolean }
interface MRoom { id: string; code: string; name_en: string; name_ar: string | null; grade: string | null; served_by: string | null }
interface MapData { site_id: string | null; assets: MAsset[]; rooms: MRoom[]; classes: Record<string, string>; can_edit: boolean }
type Item = { kind: "room"; id: string } | { kind: "asset"; id: string; role: Role };
type Target = string | null;            // "a:<asset>", "r:<room>" or null (the tray)

export function SystemMap() {
  const { t, lang } = useI18n();
  const toast = useToast();
  const { me } = useSession();
  const sites = me?.sites ?? [];
  const [site, setSite] = useState<string>(sites[0]?.id ?? "");
  const data = useLoad(() => get<MapData>(`/api/qual/map${site ? `?site_id=${site}` : ""}`), [site]);
  const [rooms, setRooms] = useState<MRoom[]>([]);
  const [assets, setAssets] = useState<MAsset[]>([]);
  const [moves, setMoves] = useState<Record<string, { item: Item; to: Target }>>({});
  const [drag, setDrag] = useState<Item | null>(null);
  const [over, setOver] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [reason, setReason] = useState("");
  const [asking, setAsking] = useState(false);
  const [adding, setAdding] = useState<null | { kind: "filter"; room: MRoom } | { kind: "point"; system: MAsset }>(null);
  const [q, setQ] = useState("");
  useEffect(() => { if (data.data) { setRooms(data.data.rooms); setAssets(data.data.assets); setMoves({}); } }, [data.data]);
  const edit = !!data.data?.can_edit;
  const nm = (x: { name_en: string; name_ar: string | null }) => (lang === "ar" && x.name_ar ? x.name_ar : x.name_en);
  const roomIds = useMemo(() => new Set(rooms.map((r) => r.id)), [rooms]);
  const [allUtil, setAllUtil] = useState(false);
  const allSystems = assets.filter((a) => a.role === "system");
  const ahus = allSystems.filter((a) => a.class_code === "AHU" || rooms.some((r) => r.served_by === a.id));
  const relevant = (a: MAsset) => ahus.includes(a) || a.qualification_required || ["N2GEN", "PSG"].includes(a.class_code)
    || assets.some((x) => x.role === "point" && x.parent_id === a.id);
  const hidden = allSystems.filter((a) => !relevant(a));
  const systems = [...ahus, ...allSystems.filter((a) => !ahus.includes(a) && (allUtil || relevant(a)))];
  const equipment = assets.filter((a) => a.role === "equipment");
  const match = (s: string) => !q || s.toLowerCase().includes(q.toLowerCase());

  // ---- what may go where
  const allowed = (it: Item, target: Target): boolean => {
    if (it.kind === "room") return target === null || (!!target?.startsWith("a:") && ahus.some((s) => `a:${s.id}` === target));
    if (it.role === "filter") return target === null || !!target?.startsWith("r:") || (!!target?.startsWith("a:") && equipment.some((e) => `a:${e.id}` === target));
    if (it.role === "point") return target === null || (!!target?.startsWith("a:") && systems.some((s) => !ahus.includes(s) && `a:${s.id}` === target));
    if (it.role === "equipment") return !!target?.startsWith("r:");
    return false;
  };
  const apply = (it: Item, target: Target) => {
    if (!allowed(it, target)) return;
    if (it.kind === "room") {
      setRooms((rs) => rs.map((r) => (r.id === it.id ? { ...r, served_by: target ? target.slice(2) : null } : r)));
    } else {
      setAssets((as) => as.map((a) => {
        if (a.id !== it.id) return a;
        if (target === null) return { ...a, parent_id: null };
        if (target.startsWith("r:")) { const r = rooms.find((x) => x.id === target.slice(2)); return { ...a, location_id: target.slice(2), location_code: r?.code ?? null, parent_id: a.role === "point" ? a.parent_id : null }; }
        const p = assets.find((x) => x.id === target.slice(2));
        return { ...a, parent_id: target.slice(2), ...(a.role === "filter" && p?.location_id ? { location_id: p.location_id, location_code: p.location_code } : {}) };
      }));
    }
    setMoves((m) => ({ ...m, [`${it.kind}:${it.id}`]: { item: it, to: target } }));
  };
  const zone = (target: Target, key: string) => ({
    onDragOver: (e: DragEvent) => { if (drag && allowed(drag, target)) { e.preventDefault(); e.stopPropagation(); setOver(key); } },
    onDragLeave: () => setOver((o) => (o === key ? null : o)),
    onDrop: (e: DragEvent) => { e.preventDefault(); e.stopPropagation(); if (drag) apply(drag, target); setDrag(null); setOver(null); },
    className: drag && allowed(drag, target) ? (over === key ? "cm-drop on" : "cm-drop can") : "",
  });
  const moved = (k: string) => (moves[k] ? "moved" : "");

  // ---- cards
  const targetsFor = (it: Item): { value: string; label: string }[] => {
    const out: { value: string; label: string }[] = [{ value: "", label: t("sm.toTray") }];
    if (it.kind === "room") ahus.forEach((s) => out.push({ value: `a:${s.id}`, label: `${s.code} · ${nm(s)}` }));
    if (it.kind === "asset" && it.role === "point") systems.filter((s) => !ahus.includes(s)).forEach((s) => out.push({ value: `a:${s.id}`, label: `${s.code} · ${nm(s)}` }));
    if (it.kind === "asset" && (it.role === "filter" || it.role === "equipment")) rooms.forEach((r) => out.push({ value: `r:${r.id}`, label: `${r.code} · ${nm(r)}` }));
    if (it.kind === "asset" && it.role === "filter") equipment.forEach((e) => out.push({ value: `a:${e.id}`, label: `${e.code} · ${nm(e)}` }));
    return it.kind === "asset" && it.role === "equipment" ? out.slice(1) : out;
  };
  const moveMenu = (it: Item) => edit ? (
    <select className="select cm-sm-move" aria-label={t("sm.moveTo")} value="" onChange={(e) => { if (e.target.value !== "-") apply(it, e.target.value || null); }}>
      <option value="-">{t("sm.moveTo")}</option>
      {targetsFor(it).map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
    </select>
  ) : null;
  const chip = (a: MAsset, icon: ReactNode) => {
    const it: Item = { kind: "asset", id: a.id, role: a.role };
    return (
      <div key={a.id} className={`cm-sm-chip ${moved(`asset:${a.id}`)}`} draggable={edit} onDragStart={(e) => { e.stopPropagation(); e.dataTransfer.effectAllowed = "move"; e.dataTransfer.setData("text/plain", a.code); setDrag(it); }}
        onDragEnd={() => { setDrag(null); setOver(null); }}>
        {edit && <LuGripVertical className="grip" aria-hidden />}{icon}<span className="mono-id">{a.code}</span><span className="small subtle grow">{nm(a)}</span>{moveMenu(it)}
      </div>
    );
  };
  const roomCard = (r: MRoom) => {
    const filters = assets.filter((a) => a.role === "filter" && !a.parent_id && a.location_id === r.id);
    const eq = assets.filter((a) => a.role === "equipment" && a.location_id === r.id);
    const it: Item = { kind: "room", id: r.id };
    const z = zone(`r:${r.id}`, `r:${r.id}`);
    return (
      <div key={r.id} {...z} className={`cm-sm-room ${moved(`room:${r.id}`)} ${z.className}`} draggable={edit}
        onDragStart={(e) => { e.stopPropagation(); e.dataTransfer.effectAllowed = "move"; e.dataTransfer.setData("text/plain", r.code); setDrag(it); }}
        onDragEnd={() => { setDrag(null); setOver(null); }}>
        <div className="cm-sm-room-head">{edit && <LuGripVertical className="grip" aria-hidden />}<LuDoorOpen aria-hidden />
          <strong className="mono-id">{r.code}</strong><span className="small grow">{nm(r)}</span>
          {r.grade && r.grade !== "none" && <Badge tone={r.grade === "A" || r.grade === "B" ? "brand" : undefined}>{r.grade}</Badge>}
          {moveMenu(it)}</div>
        {filters.map((f) => chip(f, <LuFilter aria-hidden />))}
        {eq.map((f) => chip(f, <LuFan aria-hidden />))}
        {edit && data.data?.classes.HEPA && <button type="button" className="cm-sm-add" onClick={() => setAdding({ kind: "filter", room: r })}><LuPlus aria-hidden /> {t("sm.addFilter")}</button>}
      </div>
    );
  };

  if (data.error) return <div className="panel"><LoadError error={data.error} onRetry={data.reload} /></div>;
  const count = Object.keys(moves).length;
  const trayRooms = rooms.filter((r) => !r.served_by && match(`${r.code} ${r.name_en}`));
  const trayFilters = assets.filter((a) => a.role === "filter" && !a.parent_id && !(a.location_id && roomIds.has(a.location_id)) && match(`${a.code} ${a.name_en}`));
  const trayPoints = assets.filter((a) => a.role === "point" && !a.parent_id && match(`${a.code} ${a.name_en}`));
  const trayEq = assets.filter((a) => a.role === "equipment" && !(a.location_id && roomIds.has(a.location_id)) && match(`${a.code} ${a.name_en}`));
  const save = async () => {
    if (!data.data?.site_id) return;
    setSaving(true);
    try {
      const out = await post<MapData>("/api/qual/map", { site_id: data.data.site_id, reason: reason.trim(),
        moves: Object.values(moves).map(({ item, to }) => ({ kind: item.kind, id: item.id, to })) });
      data.setData(out); setAsking(false); setReason(""); toast(t("sm.saved", { n: count }));
    } catch (e) { toast(errorText(e, t)); } finally { setSaving(false); }
  };
  return (
    <>
      <Link to="/qualification" className="back-link"><LuArrowLeft className="flip-rtl" aria-hidden /> {t("qlw.title")}</Link>
      <PageHead title={t("sm.title")} lead={t("sm.lead")} actions={edit && <>
        <Button icon={<LuRotateCcw />} disabled={!count} onClick={() => data.data && (setRooms(data.data.rooms), setAssets(data.data.assets), setMoves({}))}>{t("sm.discard")}</Button>
        <Button variant="primary" icon={<LuSave />} disabled={!count} onClick={() => setAsking(true)}>{count ? t("sm.save", { n: count }) : t("sm.saveNone")}</Button></>} />
      <div className="toolbar" style={{ padding: 0, marginBottom: 12 }}>
        {sites.length > 1 && <select className="select" aria-label={t("assets.filter.site")} value={site} onChange={(e) => setSite(e.target.value)}>
          {sites.map((s) => <option key={s.id} value={s.id}>{s.code} · {s.name}</option>)}</select>}
        <input className="input" type="search" style={{ maxWidth: 260 }} placeholder={t("sm.search")} aria-label={t("sm.search")} value={q} onChange={(e) => setQ(e.target.value)} />
        {hidden.length > 0 && <label className="small cm-sm-toggle"><input type="checkbox" checked={allUtil} onChange={(e) => setAllUtil(e.target.checked)} /> {t("sm.allUtil", { n: hidden.length })}</label>}
        {count > 0 && <span className="small text-warn">{t("sm.pending", { n: count })}</span>}
      </div>
      {!edit && data.data && <Notice>{t("sm.readOnly")}</Notice>}
      {!data.data ? <div className="panel"><div className="panel-body"><div className="skeleton" style={{ width: "40%" }} /></div></div> : (
        <div className="cm-sm">
          <aside {...zone(null, "tray")} className={`cm-sm-tray ${zone(null, "tray").className}`}>
            <h3>{t("sm.tray")}</h3>
            <p className="small muted">{t("sm.trayLead")}</p>
            <TraySection title={t("sm.rooms")} n={trayRooms.length}>{trayRooms.map((r) => roomCard(r))}</TraySection>
            <TraySection title={t("sm.filters")} n={trayFilters.length}>{trayFilters.map((a) => chip(a, <LuFilter aria-hidden />))}</TraySection>
            <TraySection title={t("sm.points")} n={trayPoints.length}>{trayPoints.map((a) => chip(a, <LuPlug aria-hidden />))}</TraySection>
            <TraySection title={t("sm.equipment")} n={trayEq.length}>{trayEq.map((a) => chip(a, <LuFan aria-hidden />))}</TraySection>
          </aside>
          <div className="cm-sm-cols">
            {systems.map((s) => {
              const sRooms = rooms.filter((r) => r.served_by === s.id && match(`${r.code} ${r.name_en}`));
              const pts = assets.filter((a) => a.role === "point" && a.parent_id === s.id);
              const z = zone(`a:${s.id}`, `a:${s.id}`);
              const ahu = s.class_code === "AHU";
              return (
                <section key={s.id} {...z} className={`cm-sm-col ${z.className}`}>
                  <div className="cm-sm-col-head">{ahu ? <LuWind aria-hidden /> : <LuServer aria-hidden />}<strong className="mono-id">{s.code}</strong>
                    <span className="small muted">{nm(s)}</span></div>
                  {sRooms.map((r) => roomCard(r))}
                  {pts.map((a) => chip(a, <LuPlug aria-hidden />))}
                  {!sRooms.length && !pts.length && <div className="cm-sm-empty small subtle">{ahu ? t("sm.dropRooms") : t("sm.dropPoints")}</div>}
                  {edit && !ahu && data.data?.classes.POU && <button type="button" className="cm-sm-add" onClick={() => setAdding({ kind: "point", system: s })}><LuPlus aria-hidden /> {t("sm.addPoint")}</button>}
                </section>
              );
            })}
            {equipment.map((e) => {
              const fl = assets.filter((a) => a.role === "filter" && a.parent_id === e.id);
              const z = zone(`a:${e.id}`, `a:${e.id}`);
              return (
                <section key={e.id} {...z} className={`cm-sm-col eq ${z.className}`}>
                  <div className="cm-sm-col-head"><LuFan aria-hidden /><strong className="mono-id">{e.code}</strong><span className="small muted">{nm(e)}</span></div>
                  <div className="small subtle">{e.location_code ? t("sm.inRoom", { room: e.location_code }) : t("sm.noRoom")}</div>
                  {fl.map((a) => chip(a, <LuFilter aria-hidden />))}
                  {!fl.length && <div className="cm-sm-empty small subtle">{t("sm.dropFilters")}</div>}
                </section>
              );
            })}
          </div>
        </div>
      )}
      {asking && (
        <Dialog title={t("sm.save", { n: count })} onClose={() => setAsking(false)} footer={<>
          <Button onClick={() => setAsking(false)}>{t("common.cancel")}</Button>
          <Button variant="primary" busy={saving} disabled={reason.trim().length < 3} onClick={save}>{t("common.save")}</Button></>}>
          <p className="small muted">{t("sm.reasonLead")}</p>
          <TextField label={t("rm.f.reason")} value={reason} onChange={setReason} maxLength={500} />
        </Dialog>
      )}
      {adding && data.data && <AddDialog what={adding} classes={data.data.classes} siteId={data.data.site_id!} rooms={rooms}
        onClose={() => setAdding(null)} onDone={() => { setAdding(null); data.reload(); }} />}
    </>
  );
}

function TraySection({ title, n, children }: { title: string; n: number; children: ReactNode }) {
  if (!n) return null;
  return <div className="cm-sm-tray-sec"><div className="small muted cm-sm-tray-title">{title} · {n}</div>{children}</div>;
}

function AddDialog({ what, classes, siteId, rooms, onClose, onDone }: { what: { kind: "filter"; room: MRoom } | { kind: "point"; system: MAsset };
  classes: Record<string, string>; siteId: string; rooms: MRoom[]; onClose: () => void; onDone: () => void }) {
  const { t } = useI18n();
  const toast = useToast();
  const base = what.kind === "filter" ? `HEPA-${what.room.code.replace(/^R-/, "")}-` : `${what.system.code}-P`;
  const [code, setCode] = useState(`${base}1`);
  const [name, setName] = useState(what.kind === "filter" ? `Terminal HEPA filter – ${what.room.code}` : `Point of use – ${what.system.code}`);
  const [room, setRoom] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const add = async () => {
    setBusy(true); setErr(null);
    try {
      await post("/api/assets", { site_id: siteId, code: code.trim(), name_en: name.trim(),
        class_id: what.kind === "filter" ? classes.HEPA : classes.POU,
        location_id: what.kind === "filter" ? what.room.id : room || null, parent_id: what.kind === "point" ? what.system.id : null });
      toast(t("sm.added", { code })); onDone();
    } catch (e) { setErr(errorText(e, t)); } finally { setBusy(false); }
  };
  return (
    <Dialog title={what.kind === "filter" ? `${t("sm.addFilter")} · ${what.room.code}` : `${t("sm.addPoint")} · ${what.system.code}`} onClose={onClose}
      footer={<><Button onClick={onClose}>{t("common.cancel")}</Button><Button variant="primary" busy={busy} disabled={!code.trim() || !name.trim()} onClick={add}>{t("common.create")}</Button></>}>
      {err && <Notice tone="danger">{err}</Notice>}
      <TextField label={t("common.code")} value={code} onChange={(v) => setCode(v.toUpperCase())} maxLength={40} dir="ltr" />
      <TextField label={t("af.name_en")} value={name} onChange={setName} maxLength={200} />
      {what.kind === "point" && <div className="field"><label htmlFor="sm-room">{t("sm.usedIn")}</label>
        <select id="sm-room" className="select" value={room} onChange={(e) => setRoom(e.target.value)}>
          <option value="">—</option>{rooms.map((r) => <option key={r.id} value={r.id}>{r.code} · {r.name_en}</option>)}</select></div>}
    </Dialog>
  );
}

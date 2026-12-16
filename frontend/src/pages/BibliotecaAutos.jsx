import React, { useCallback, useEffect, useRef, useState } from 'react';
import { libraryAPI, mediaUrl } from '../lib/api';
import { Card, CardContent } from '../components/ui/card';
import { Button } from '../components/ui/button';
import { Input } from '../components/ui/input';
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogDescription } from '../components/ui/dialog';
import { OrderStatusBadge } from '../components/OrderStatusBadge';
import { toast } from 'sonner';
import { Library, Search, Loader2, Car, Image as ImageIcon, Video, ChevronLeft, ChevronRight, X, Camera, BadgeCheck, ScanLine, Plus, Clock } from 'lucide-react';

const fmt = (iso) => iso ? new Date(iso).toLocaleString('es-CO', { timeZone: 'America/Bogota', day: '2-digit', month: 'short', year: 'numeric', hour: 'numeric', minute: '2-digit' }) : '';
const fmtTime = (iso) => iso ? new Date(iso).toLocaleString('es-CO', { timeZone: 'America/Bogota', day: '2-digit', month: 'short', hour: 'numeric', minute: '2-digit' }) : '';

// Con "ahorro de datos" activo en el celular no se precargan fotos grandes ni videos
const saveData = typeof navigator !== 'undefined' && !!navigator.connection?.saveData;

// Memoria de la sesión: listas y detalles ya vistos se muestran al instante
const listCache = new Map();
const detailCache = new Map();
const warmed = new Set();

const warmImage = (path) => {
    const url = mediaUrl(path);
    if (!url || warmed.has(url)) return;
    warmed.add(url);
    const img = new Image();
    img.decoding = 'async';
    img.src = url;
};

const allPhotos = (d) => [
    ...(d.registros || []).flatMap(r => [r, ...((r.inspection && r.inspection.photos) || [])]),
    ...(d.services || []).flatMap(s => [...(s.inspection_photos || []), ...(s.quality_photos || [])]),
];

const fetchDetail = (plate, fresh = false) => {
    if (fresh) detailCache.delete(plate);
    if (!detailCache.has(plate)) {
        const p = libraryAPI.getPlate(plate).then(r => r.data).catch((e) => { detailCache.delete(plate); throw e; });
        detailCache.set(plate, p);
    }
    return detailCache.get(plate);
};

// Precarga un auto: sus datos y las miniaturas de todas sus fotos
const prefetchVehicle = (plate) => {
    fetchDetail(plate).then((d) => allPhotos(d).forEach(p => warmImage(p.thumb))).catch(() => {});
};

// Reduce la foto en el celular antes de enviarla (máx. 1600 px, JPEG)
const resizePhoto = (file) => new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onerror = reject;
    reader.onload = () => {
        const img = new Image();
        img.onerror = reject;
        img.onload = () => {
            const k = Math.min(1, 1600 / Math.max(img.width, img.height));
            const c = document.createElement('canvas');
            c.width = Math.round(img.width * k);
            c.height = Math.round(img.height * k);
            c.getContext('2d').drawImage(img, 0, 0, c.width, c.height);
            resolve(c.toDataURL('image/jpeg', 0.85));
        };
        img.src = reader.result;
    };
    reader.readAsDataURL(file);
});

const VideoBlock = ({ label, src }) => {
    const [state, setState] = useState('loading');
    return (
        <div className="space-y-2">
            <p className="text-sm font-medium flex items-center gap-1.5"><Video className="w-4 h-4 text-primary" /> {label}</p>
            <div className="relative">
                <video
                    src={mediaUrl(src)}
                    controls
                    playsInline
                    preload={saveData ? 'metadata' : 'auto'}
                    className="w-full rounded-lg border bg-black max-h-80"
                    onLoadedData={() => setState('ok')}
                    onCanPlay={() => setState('ok')}
                    onError={() => setState('error')}
                />
                {state === 'loading' && (
                    <span className="absolute top-2 left-2 text-xs bg-black/70 text-white rounded px-2 py-1 flex items-center gap-1">
                        <Loader2 className="w-3 h-3 animate-spin" /> Cargando video…
                    </span>
                )}
            </div>
            {state === 'error' && <p className="text-sm text-red-400">No se pudo cargar el video.</p>}
        </div>
    );
};

// Cuadrícula de fotos; cada foto puede llevar su fecha y hora (caption)
const PhotoGrid = ({ title, icon: Icon, photos, onOpen }) => photos.length === 0 ? null : (
    <div className="space-y-2">
        <p className="text-sm font-medium flex items-center gap-1.5"><Icon className="w-4 h-4 text-primary" /> {title} ({photos.length})</p>
        <div className="grid grid-cols-3 sm:grid-cols-4 gap-2">
            {photos.map((p, i) => (
                <button
                    key={p.thumb}
                    type="button"
                    onClick={() => onOpen(i)}
                    onPointerEnter={() => warmImage(p.full)}
                    className="relative aspect-square rounded-md overflow-hidden border bg-muted hover:ring-2 hover:ring-primary"
                >
                    <img src={mediaUrl(p.thumb)} alt={`${title} ${i + 1}`} className="w-full h-full object-cover" loading="lazy" decoding="async" />
                    {p.caption && (
                        <span className="absolute bottom-0 inset-x-0 bg-black/70 text-white text-[10px] leading-tight px-1 py-0.5 text-left">{p.caption}</span>
                    )}
                </button>
            ))}
        </div>
    </div>
);

export const BibliotecaAutos = () => {
    const [q, setQ] = useState('');
    const [query, setQuery] = useState('');
    const [page, setPage] = useState(1);
    const [data, setData] = useState(() => listCache.get('|1') || { items: [], total: 0, pages: 1, page: 1 });
    const [loading, setLoading] = useState(!listCache.has('|1'));
    const [detail, setDetail] = useState(null);
    const [loadingDetail, setLoadingDetail] = useState(false);
    const [lightbox, setLightbox] = useState(null); // { list, index }
    const [adding, setAdding] = useState(false);
    const openPlate = useRef(null);
    const addRef = useRef(null);

    const load = useCallback(async () => {
        const key = `${query}|${page}`;
        const cached = listCache.get(key);
        if (cached) setData(cached);
        setLoading(!cached);
        try {
            const res = await libraryAPI.list(query, page);
            listCache.set(key, res.data);
            setData(res.data);
            // Precarga: las miniaturas de la página siguiente y los primeros autos de esta
            if (res.data.page < res.data.pages) {
                libraryAPI.list(query, page + 1).then(r => {
                    listCache.set(`${query}|${page + 1}`, r.data);
                    r.data.items.forEach(v => v.thumb && warmImage(v.thumb));
                }).catch(() => {});
            }
            if (!saveData) res.data.items.slice(0, 4).forEach(v => prefetchVehicle(v.plate));
        } catch {
            if (!cached) setData({ items: [], total: 0, pages: 1, page: 1 });
        } finally {
            setLoading(false);
        }
    }, [query, page]);
    useEffect(() => { load(); }, [load]);
    useEffect(() => {
        const t = setTimeout(() => { setPage(1); setQuery(q.trim()); }, 350);
        return () => clearTimeout(t);
    }, [q]);

    const openVehicle = async (v, fresh = false) => {
        openPlate.current = v.plate;
        if (!fresh) setDetail({ plate: v.plate, _partial: true });
        setLoadingDetail(!fresh);
        try {
            const d = await fetchDetail(v.plate, fresh);
            if (openPlate.current !== v.plate) return;
            setDetail(d);
            // Precarga las fotos grandes para que al tocarlas abran al instante
            if (!saveData) allPhotos(d).slice(0, 8).forEach(p => warmImage(p.full));
        } catch {
            setDetail(null);
        } finally {
            if (openPlate.current === v.plate) setLoadingDetail(false);
        }
    };

    // Calidad agrega fotos al auto (hasta 5 horas después de su último registro)
    const onAddFiles = async (e) => {
        const files = [...(e.target.files || [])].slice(0, 10);
        e.target.value = '';
        if (!files.length || !detail) return;
        setAdding(true);
        try {
            const photos = await Promise.all(files.map(resizePhoto));
            const res = await libraryAPI.addPhotos(detail.plate, photos);
            toast.success(`${res.data.added} foto(s) agregada(s) a ${detail.plate}${res.data.linked ? ' y al servicio de hoy' : ''}`);
            listCache.clear();
            await openVehicle({ plate: detail.plate }, true);
            load();
        } catch (error) {
            const d = error.response?.data?.detail;
            toast.error(typeof d === 'string' ? d : 'No se pudieron agregar las fotos');
            if (error.response?.status === 403) openVehicle({ plate: detail.plate }, true);
        } finally {
            setAdding(false);
        }
    };

    // En la foto grande, precarga la anterior y la siguiente
    useEffect(() => {
        if (!lightbox) return;
        const { list, index } = lightbox;
        [index - 1, index + 1].forEach(i => list[i] && warmImage(list[i].full));
        const onKey = (e) => {
            if (e.key === 'ArrowRight') setLightbox(l => (l && l.index < l.list.length - 1 ? { ...l, index: l.index + 1 } : l));
            if (e.key === 'ArrowLeft') setLightbox(l => (l && l.index > 0 ? { ...l, index: l.index - 1 } : l));
            if (e.key === 'Escape') setLightbox(null);
        };
        window.addEventListener('keydown', onKey);
        return () => window.removeEventListener('keydown', onKey);
    }, [lightbox]);

    const registros = (detail?.registros || []).map(r => ({
        ...r, caption: `${fmtTime(r.at)}${r.added ? ' · agregada' : ''}`,
    }));
    const records360 = (detail?.registros || []).filter(r => r.inspection);
    const current = lightbox ? lightbox.list[lightbox.index] : null;

    return (
        <div className="space-y-6" data-testid="biblioteca-page">
            <div>
                <h1 className="font-heading text-3xl font-bold flex items-center gap-2"><Library className="w-7 h-7 text-primary" /> Biblioteca de autos</h1>
                <p className="text-muted-foreground mt-1">Un auto por placa, con sus fotos y videos: fotos registradas por Calidad, Revisión 360° y control de calidad.</p>
            </div>

            <div className="relative max-w-md">
                <Search className="absolute left-3 top-1/2 -translate-y-1/2 w-4 h-4 text-muted-foreground" />
                <Input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Buscar por placa, cliente o marca…" className="pl-10" data-testid="biblioteca-search" />
            </div>

            {loading ? (
                <div className="grid gap-3 grid-cols-2 sm:grid-cols-3 lg:grid-cols-4 xl:grid-cols-5">
                    {Array.from({ length: 10 }).map((_, i) => (
                        <Card key={i} className="overflow-hidden animate-pulse">
                            <div className="aspect-video bg-muted" />
                            <CardContent className="p-3 space-y-2"><div className="h-4 w-16 bg-muted rounded" /><div className="h-3 w-24 bg-muted rounded" /></CardContent>
                        </Card>
                    ))}
                </div>
            ) : data.items.length === 0 ? (
                <Card><CardContent className="p-8 text-center text-muted-foreground">{query ? 'No hay autos que coincidan con la búsqueda.' : 'Todavía no hay autos con fotos o videos.'}</CardContent></Card>
            ) : (
                <>
                    <p className="text-sm text-muted-foreground">{data.total} auto(s)</p>
                    <div className="grid gap-3 grid-cols-2 sm:grid-cols-3 lg:grid-cols-4 xl:grid-cols-5">
                        {data.items.map(v => (
                            <button
                                key={v.plate}
                                type="button"
                                onClick={() => openVehicle(v)}
                                onPointerEnter={() => prefetchVehicle(v.plate)}
                                onTouchStart={() => prefetchVehicle(v.plate)}
                                className="text-left"
                                data-testid={`lib-card-${v.plate}`}
                            >
                                <Card className="overflow-hidden hover:ring-2 hover:ring-primary transition-all h-full">
                                    <div className="aspect-video bg-muted flex items-center justify-center">
                                        {v.thumb
                                            ? <img src={mediaUrl(v.thumb)} alt={v.plate} className="w-full h-full object-cover" loading="lazy" decoding="async" />
                                            : <Car className="w-10 h-10 text-muted-foreground" />}
                                    </div>
                                    <CardContent className="p-3 space-y-1">
                                        <p className="font-mono font-bold">{v.plate}</p>
                                        <p className="text-xs text-muted-foreground truncate">
                                            {v.registered_only ? 'Registrado por Calidad · sin servicio' : `${[v.brand, v.model].filter(Boolean).join(' ')} · ${v.client_name || ''}`}
                                        </p>
                                        <div className="flex flex-wrap gap-x-2 gap-y-0.5 text-xs text-muted-foreground">
                                            <span className="flex items-center gap-0.5"><ImageIcon className="w-3 h-3" />{v.photos}</span>
                                            {v.videos > 0 && <span className="flex items-center gap-0.5"><Video className="w-3 h-3" />{v.videos}</span>}
                                            {v.services > 1 && <span>{v.services} servicios</span>}
                                            {v.quality && <span className="flex items-center gap-0.5 text-emerald-400"><BadgeCheck className="w-3 h-3" />Calidad</span>}
                                        </div>
                                        <p className="text-[11px] text-muted-foreground">{fmtTime(v.last)}</p>
                                    </CardContent>
                                </Card>
                            </button>
                        ))}
                    </div>
                    {data.pages > 1 && (
                        <div className="flex items-center justify-center gap-3">
                            <Button variant="outline" size="sm" disabled={page <= 1} onClick={() => setPage(p => p - 1)}><ChevronLeft className="w-4 h-4" /></Button>
                            <span className="text-sm">Página {data.page} de {data.pages}</span>
                            <Button variant="outline" size="sm" disabled={page >= data.pages} onClick={() => setPage(p => p + 1)}><ChevronRight className="w-4 h-4" /></Button>
                        </div>
                    )}
                </>
            )}

            <input ref={addRef} type="file" accept="image/*" capture="environment" multiple className="hidden" onChange={onAddFiles} data-testid="lib-add-input" />

            <Dialog open={!!detail} onOpenChange={(v) => { if (!v) { openPlate.current = null; setDetail(null); setLightbox(null); } }}>
                <DialogContent className="max-w-3xl max-h-[90vh] overflow-y-auto" data-testid="biblioteca-detail">
                    <DialogHeader>
                        <DialogTitle className="flex items-center gap-2 flex-wrap">
                            <span className="font-mono">{detail?.plate}</span>
                            {detail?.status && <OrderStatusBadge status={detail.status} />}
                        </DialogTitle>
                        <DialogDescription>
                            {detail && !detail._partial && (detail.services?.length
                                ? `${[detail.brand, detail.model, detail.color].filter(Boolean).join(' · ')} · ${detail.client_name || ''}`
                                : 'Registrado por Calidad, sin servicio')}
                        </DialogDescription>
                    </DialogHeader>
                    {loadingDetail ? (
                        <div className="grid grid-cols-3 sm:grid-cols-4 gap-2">
                            {Array.from({ length: 8 }).map((_, i) => <div key={i} className="aspect-square rounded-md bg-muted animate-pulse" />)}
                        </div>
                    ) : detail && !detail._partial && (
                        <div className="space-y-5">
                            {detail.can_add ? (
                                <div className="rounded-lg border border-primary/40 bg-primary/5 p-3 flex flex-col sm:flex-row sm:items-center justify-between gap-2" data-testid="lib-add-box">
                                    <p className="text-sm flex items-center gap-1.5"><Clock className="w-4 h-4 text-primary" /> Puedes agregar fotos hasta el {fmt(detail.add_until)}</p>
                                    <Button size="sm" onClick={() => addRef.current?.click()} disabled={adding} data-testid="lib-add-btn">
                                        {adding ? <Loader2 className="w-4 h-4 mr-1.5 animate-spin" /> : <Plus className="w-4 h-4 mr-1.5" />} Agregar fotos
                                    </Button>
                                </div>
                            ) : detail.add_until && (
                                <p className="text-xs text-muted-foreground flex items-center gap-1.5"><Clock className="w-3.5 h-3.5" /> El plazo para agregar fotos terminó el {fmt(detail.add_until)} (5 horas).</p>
                            )}

                            <PhotoGrid title="Fotos registradas por Calidad" icon={Camera} photos={registros} onOpen={(i) => setLightbox({ list: registros, index: i })} />

                            {records360.map(r => {
                                const list = r.inspection.photos.map(p => ({ ...p, caption: fmtTime(r.inspection.at) }));
                                return (
                                    <div key={`r360-${r.id}`} className="space-y-2">
                                        <PhotoGrid title={`Revisión 360° de Calidad · ${fmt(r.inspection.at)}`} icon={ScanLine} photos={list} onOpen={(i) => setLightbox({ list, index: i })} />
                                        {r.inspection.notes && <p className="text-xs text-muted-foreground">Nota: {r.inspection.notes}</p>}
                                        {r.inspection.video && <VideoBlock label="Video de la Revisión 360°" src={r.inspection.video} />}
                                    </div>
                                );
                            })}

                            {(detail.services || []).map(s => {
                                const p360 = (s.inspection_photos || []).map(p => ({ ...p, caption: fmtTime(s.inspection_at) }));
                                const pq = (s.quality_photos || []).map(p => ({ ...p, caption: fmtTime(s.quality_checked_at) }));
                                return (
                                    <div key={s.id} className="space-y-4 border-t pt-4">
                                        <p className="text-sm font-semibold flex items-center gap-2 flex-wrap">
                                            Servicio {s.order_code ? `#${s.order_code}` : ''} · {s.date} <OrderStatusBadge status={s.status} />
                                        </p>
                                        <div className="space-y-2">
                                            <PhotoGrid title={`Revisión 360°${s.inspection_at ? ' · ' + fmt(s.inspection_at) : ''}`} icon={ScanLine} photos={p360} onOpen={(i) => setLightbox({ list: p360, index: i })} />
                                            {s.inspection_notes && <p className="text-xs text-muted-foreground">Nota: {s.inspection_notes}</p>}
                                        </div>
                                        {s.video_360 && <VideoBlock label="Video de la Revisión 360°" src={s.video_360} />}
                                        <div className="space-y-2">
                                            <PhotoGrid title={`Control de calidad${s.quality_checked_at ? ' · ' + fmt(s.quality_checked_at) : ''}${s.quality_by_name ? ' · ' + s.quality_by_name : ''}`} icon={BadgeCheck} photos={pq} onOpen={(i) => setLightbox({ list: pq, index: i })} />
                                            {s.quality_notes && <p className="text-xs text-muted-foreground">Nota: {s.quality_notes}</p>}
                                        </div>
                                        {s.video_quality && <VideoBlock label="Video del control de calidad" src={s.video_quality} />}
                                    </div>
                                );
                            })}
                        </div>
                    )}
                </DialogContent>
            </Dialog>

            {lightbox && current && (
                <div className="fixed inset-0 z-[60] bg-black/90 flex items-center justify-center p-4" onClick={() => setLightbox(null)} data-testid="biblioteca-lightbox">
                    <button type="button" className="absolute top-4 right-4 text-white" onClick={() => setLightbox(null)} aria-label="Cerrar"><X className="w-7 h-7" /></button>
                    {lightbox.index > 0 && (
                        <button type="button" className="absolute left-3 text-white p-2" aria-label="Anterior" onClick={(e) => { e.stopPropagation(); setLightbox(l => ({ ...l, index: l.index - 1 })); }}><ChevronLeft className="w-9 h-9" /></button>
                    )}
                    {/* La miniatura se ve al instante de fondo mientras llega la foto grande */}
                    <div className="relative max-w-full max-h-full" onClick={(e) => e.stopPropagation()}>
                        <img src={mediaUrl(current.thumb)} alt="" aria-hidden className="absolute inset-0 w-full h-full object-contain blur-sm" />
                        <img key={current.full} src={mediaUrl(current.full)} alt="Foto" className="relative max-w-[92vw] max-h-[85vh] object-contain" decoding="async" />
                    </div>
                    {lightbox.index < lightbox.list.length - 1 && (
                        <button type="button" className="absolute right-3 text-white p-2" aria-label="Siguiente" onClick={(e) => { e.stopPropagation(); setLightbox(l => ({ ...l, index: l.index + 1 })); }}><ChevronRight className="w-9 h-9" /></button>
                    )}
                    <span className="absolute bottom-4 text-white text-sm text-center">
                        {lightbox.index + 1} / {lightbox.list.length}
                        {current.caption && <><br />{current.caption}{current.by ? ` · ${current.by}` : ''}</>}
                    </span>
                </div>
            )}
        </div>
    );
};

export default BibliotecaAutos;

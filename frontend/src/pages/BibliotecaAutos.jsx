import React, { useCallback, useEffect, useRef, useState } from 'react';
import { libraryAPI, mediaUrl } from '../lib/api';
import { Card, CardContent } from '../components/ui/card';
import { Button } from '../components/ui/button';
import { Input } from '../components/ui/input';
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogDescription } from '../components/ui/dialog';
import { OrderStatusBadge } from '../components/OrderStatusBadge';
import { Library, Search, Loader2, Car, Image as ImageIcon, Video, ChevronLeft, ChevronRight, X, Camera, BadgeCheck, ScanLine } from 'lucide-react';

const fmt = (iso) => iso ? new Date(iso).toLocaleString('es-CO', { timeZone: 'America/Bogota', day: '2-digit', month: 'short', year: 'numeric', hour: 'numeric', minute: '2-digit' }) : '';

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

const fetchDetail = (id) => {
    if (!detailCache.has(id)) {
        const p = libraryAPI.get(id).then(r => r.data).catch((e) => { detailCache.delete(id); throw e; });
        detailCache.set(id, p);
    }
    return detailCache.get(id);
};

// Precarga un auto: sus datos y las miniaturas de todas sus fotos
const prefetchVehicle = (id) => {
    fetchDetail(id).then((d) => {
        [...(d.registro_photos || []), ...(d.inspection_photos || []), ...(d.quality_photos || [])].forEach(p => warmImage(p.thumb));
    }).catch(() => {});
};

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
                    className="aspect-square rounded-md overflow-hidden border bg-muted hover:ring-2 hover:ring-primary"
                >
                    <img src={mediaUrl(p.thumb)} alt={`${title} ${i + 1}`} className="w-full h-full object-cover" loading="lazy" decoding="async" />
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
    const openId = useRef(null);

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
            if (!saveData) res.data.items.slice(0, 4).forEach(v => prefetchVehicle(v.id));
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

    const openVehicle = async (v) => {
        openId.current = v.id;
        setDetail({ ...v, _partial: true });
        setLoadingDetail(true);
        try {
            const d = await fetchDetail(v.id);
            if (openId.current !== v.id) return;
            setDetail(d);
            // Precarga las fotos grandes para que al tocarlas abran al instante
            if (!saveData) {
                [...(d.registro_photos || []), ...(d.inspection_photos || []), ...(d.quality_photos || [])]
                    .slice(0, 8).forEach(p => warmImage(p.full));
            }
        } catch {
            setDetail(null);
        } finally {
            if (openId.current === v.id) setLoadingDetail(false);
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

    const registro = detail?.registro_photos || [];
    const p360 = detail?.inspection_photos || [];
    const pq = detail?.quality_photos || [];
    const current = lightbox ? lightbox.list[lightbox.index] : null;

    return (
        <div className="space-y-6" data-testid="biblioteca-page">
            <div>
                <h1 className="font-heading text-3xl font-bold flex items-center gap-2"><Library className="w-7 h-7 text-primary" /> Biblioteca de autos</h1>
                <p className="text-muted-foreground mt-1">Fotos y videos de cada vehículo: Revisión 360°, control de calidad y fotos registradas.</p>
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
                                key={v.id}
                                type="button"
                                onClick={() => openVehicle(v)}
                                onPointerEnter={() => prefetchVehicle(v.id)}
                                onTouchStart={() => prefetchVehicle(v.id)}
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
                                        <p className="text-xs text-muted-foreground truncate">{[v.brand, v.model].filter(Boolean).join(' ')} · {v.client_name}</p>
                                        <div className="flex flex-wrap gap-x-2 gap-y-0.5 text-xs text-muted-foreground">
                                            <span className="flex items-center gap-0.5"><ImageIcon className="w-3 h-3" />{v.photos_360 + v.photos_quality}</span>
                                            {(v.has_video_360 || v.has_video_quality) && <span className="flex items-center gap-0.5"><Video className="w-3 h-3" />{(v.has_video_360 ? 1 : 0) + (v.has_video_quality ? 1 : 0)}</span>}
                                            {v.quality_checked_at && <span className="flex items-center gap-0.5 text-emerald-400"><BadgeCheck className="w-3 h-3" />Calidad</span>}
                                        </div>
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

            <Dialog open={!!detail} onOpenChange={(v) => { if (!v) { openId.current = null; setDetail(null); setLightbox(null); } }}>
                <DialogContent className="max-w-3xl max-h-[90vh] overflow-y-auto" data-testid="biblioteca-detail">
                    <DialogHeader>
                        <DialogTitle className="flex items-center gap-2 flex-wrap">
                            <span className="font-mono">{detail?.plate}</span>
                            {detail?.status && <OrderStatusBadge status={detail.status} />}
                        </DialogTitle>
                        <DialogDescription>
                            {[detail?.brand, detail?.model, detail?.color].filter(Boolean).join(' · ')} · {detail?.client_name}
                        </DialogDescription>
                    </DialogHeader>
                    {loadingDetail ? (
                        <div className="grid grid-cols-3 sm:grid-cols-4 gap-2">
                            {Array.from({ length: 8 }).map((_, i) => <div key={i} className="aspect-square rounded-md bg-muted animate-pulse" />)}
                        </div>
                    ) : detail && !detail._partial && (
                        <div className="space-y-5">
                            <PhotoGrid title="Fotos registradas por Calidad" icon={Camera} photos={registro} onOpen={(i) => setLightbox({ list: registro, index: i })} />
                            <div className="space-y-2">
                                <PhotoGrid title={`Revisión 360°${detail.inspection_at ? ' · ' + fmt(detail.inspection_at) : ''}`} icon={ScanLine} photos={p360} onOpen={(i) => setLightbox({ list: p360, index: i })} />
                                {detail.inspection_notes && <p className="text-xs text-muted-foreground">Nota: {detail.inspection_notes}</p>}
                            </div>
                            {detail.video_360 && <VideoBlock label="Video de la Revisión 360°" src={detail.video_360} />}
                            <div className="space-y-2">
                                <PhotoGrid title={`Control de calidad${detail.quality_checked_at ? ' · ' + fmt(detail.quality_checked_at) : ''}${detail.quality_by_name ? ' · ' + detail.quality_by_name : ''}`} icon={BadgeCheck} photos={pq} onOpen={(i) => setLightbox({ list: pq, index: i })} />
                                {detail.quality_notes && <p className="text-xs text-muted-foreground">Nota: {detail.quality_notes}</p>}
                            </div>
                            {detail.video_quality && <VideoBlock label="Video del control de calidad" src={detail.video_quality} />}
                            {!registro.length && !p360.length && !pq.length && !detail.video_360 && !detail.video_quality && (
                                <p className="text-sm text-muted-foreground">Este vehículo todavía no tiene fotos ni videos.</p>
                            )}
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
                    <span className="absolute bottom-4 text-white text-sm">{lightbox.index + 1} / {lightbox.list.length}</span>
                </div>
            )}
        </div>
    );
};

export default BibliotecaAutos;

import React, { useCallback, useEffect, useState } from 'react';
import { libraryAPI } from '../lib/api';
import { Card, CardContent } from '../components/ui/card';
import { Button } from '../components/ui/button';
import { Input } from '../components/ui/input';
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogDescription } from '../components/ui/dialog';
import { OrderStatusBadge } from '../components/OrderStatusBadge';
import { Library, Search, Loader2, Car, Image as ImageIcon, Video, ChevronLeft, ChevronRight, X, Camera, BadgeCheck, ScanLine } from 'lucide-react';

const fmt = (iso) => iso ? new Date(iso).toLocaleString('es-CO', { timeZone: 'America/Bogota', day: '2-digit', month: 'short', year: 'numeric', hour: 'numeric', minute: '2-digit' }) : '';

const VideoBlock = ({ label, load }) => {
    const [url, setUrl] = useState(null);
    const [state, setState] = useState('idle');
    useEffect(() => () => { if (url) URL.revokeObjectURL(url); }, [url]);
    const open = async () => {
        setState('loading');
        try {
            const res = await load();
            setUrl(URL.createObjectURL(res.data));
            setState('ok');
        } catch {
            setState('error');
        }
    };
    return (
        <div className="space-y-2">
            <p className="text-sm font-medium flex items-center gap-1.5"><Video className="w-4 h-4 text-primary" /> {label}</p>
            {state === 'ok' ? <video src={url} controls playsInline className="w-full rounded-lg border bg-black max-h-80" />
                : state === 'loading' ? <p className="text-sm text-muted-foreground flex items-center gap-2"><Loader2 className="w-4 h-4 animate-spin" /> Cargando video…</p>
                : state === 'error' ? <p className="text-sm text-red-400">No se pudo cargar el video.</p>
                : <Button variant="outline" size="sm" onClick={open}>Ver video</Button>}
        </div>
    );
};

const PhotoGrid = ({ title, icon: Icon, photos, onOpen }) => photos.length === 0 ? null : (
    <div className="space-y-2">
        <p className="text-sm font-medium flex items-center gap-1.5"><Icon className="w-4 h-4 text-primary" /> {title} ({photos.length})</p>
        <div className="grid grid-cols-3 sm:grid-cols-4 gap-2">
            {photos.map((p, i) => (
                <button key={i} type="button" onClick={() => onOpen(i)} className="aspect-square rounded-md overflow-hidden border hover:ring-2 hover:ring-primary">
                    <img src={p.photo || p} alt={`${title} ${i + 1}`} className="w-full h-full object-cover" loading="lazy" />
                </button>
            ))}
        </div>
    </div>
);

export const BibliotecaAutos = () => {
    const [q, setQ] = useState('');
    const [query, setQuery] = useState('');
    const [page, setPage] = useState(1);
    const [data, setData] = useState({ items: [], total: 0, pages: 1 });
    const [loading, setLoading] = useState(true);
    const [detail, setDetail] = useState(null);
    const [loadingDetail, setLoadingDetail] = useState(false);
    const [lightbox, setLightbox] = useState(null); // { list, index }

    const load = useCallback(async () => {
        setLoading(true);
        try {
            const res = await libraryAPI.list(query, page);
            setData(res.data);
        } catch {
            setData({ items: [], total: 0, pages: 1 });
        } finally {
            setLoading(false);
        }
    }, [query, page]);
    useEffect(() => { load(); }, [load]);
    useEffect(() => {
        const t = setTimeout(() => { setPage(1); setQuery(q.trim()); }, 400);
        return () => clearTimeout(t);
    }, [q]);

    const openVehicle = async (v) => {
        setDetail({ ...v, loading: true });
        setLoadingDetail(true);
        try {
            const res = await libraryAPI.get(v.id);
            setDetail(res.data);
        } catch {
            setDetail(null);
        } finally {
            setLoadingDetail(false);
        }
    };

    const registro = detail?.registro_photos || [];
    const p360 = detail?.inspection_photos || [];
    const pq = detail?.quality_photos || [];
    const lbList = lightbox ? lightbox.list : [];
    const lbSrc = lightbox ? (lbList[lightbox.index]?.photo || lbList[lightbox.index]) : null;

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
                <div className="flex justify-center py-12"><Loader2 className="w-6 h-6 animate-spin text-primary" /></div>
            ) : data.items.length === 0 ? (
                <Card><CardContent className="p-8 text-center text-muted-foreground">{query ? 'No hay autos que coincidan con la búsqueda.' : 'Todavía no hay autos con fotos o videos.'}</CardContent></Card>
            ) : (
                <>
                    <p className="text-sm text-muted-foreground">{data.total} auto(s)</p>
                    <div className="grid gap-3 grid-cols-2 sm:grid-cols-3 lg:grid-cols-4 xl:grid-cols-5">
                        {data.items.map(v => (
                            <button key={v.id} type="button" onClick={() => openVehicle(v)} className="text-left" data-testid={`lib-card-${v.plate}`}>
                                <Card className="overflow-hidden hover:ring-2 hover:ring-primary transition-all h-full">
                                    <div className="aspect-video bg-muted flex items-center justify-center">
                                        {v.thumb ? <img src={v.thumb} alt={v.plate} className="w-full h-full object-cover" /> : <Car className="w-10 h-10 text-muted-foreground" />}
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

            <Dialog open={!!detail} onOpenChange={(v) => { if (!v) { setDetail(null); setLightbox(null); } }}>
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
                        <div className="flex justify-center py-10"><Loader2 className="w-6 h-6 animate-spin text-primary" /></div>
                    ) : detail && (
                        <div className="space-y-5">
                            <PhotoGrid title="Fotos registradas por Calidad" icon={Camera} photos={registro} onOpen={(i) => setLightbox({ list: registro, index: i })} />
                            <div className="space-y-2">
                                <PhotoGrid title={`Revisión 360°${detail.inspection_at ? ' · ' + fmt(detail.inspection_at) : ''}`} icon={ScanLine} photos={p360} onOpen={(i) => setLightbox({ list: p360, index: i })} />
                                {detail.inspection_notes && <p className="text-xs text-muted-foreground">Nota: {detail.inspection_notes}</p>}
                            </div>
                            {detail.has_video_360 && <VideoBlock label="Video de la Revisión 360°" load={() => libraryAPI.video360(detail.id)} />}
                            <div className="space-y-2">
                                <PhotoGrid title={`Control de calidad${detail.quality_checked_at ? ' · ' + fmt(detail.quality_checked_at) : ''}${detail.quality_by_name ? ' · ' + detail.quality_by_name : ''}`} icon={BadgeCheck} photos={pq} onOpen={(i) => setLightbox({ list: pq, index: i })} />
                                {detail.quality_notes && <p className="text-xs text-muted-foreground">Nota: {detail.quality_notes}</p>}
                            </div>
                            {detail.has_video_quality && <VideoBlock label="Video del control de calidad" load={() => libraryAPI.videoQuality(detail.id)} />}
                            {!registro.length && !p360.length && !pq.length && !detail.has_video_360 && !detail.has_video_quality && (
                                <p className="text-sm text-muted-foreground">Este vehículo todavía no tiene fotos ni videos.</p>
                            )}
                        </div>
                    )}
                </DialogContent>
            </Dialog>

            {lightbox && lbSrc && (
                <div className="fixed inset-0 z-[60] bg-black/90 flex items-center justify-center p-4" onClick={() => setLightbox(null)}>
                    <button type="button" className="absolute top-4 right-4 text-white" onClick={() => setLightbox(null)} aria-label="Cerrar"><X className="w-7 h-7" /></button>
                    {lightbox.index > 0 && (
                        <button type="button" className="absolute left-3 text-white p-2" aria-label="Anterior" onClick={(e) => { e.stopPropagation(); setLightbox(l => ({ ...l, index: l.index - 1 })); }}><ChevronLeft className="w-9 h-9" /></button>
                    )}
                    <img src={lbSrc} alt="Foto" className="max-w-full max-h-full object-contain" onClick={(e) => e.stopPropagation()} />
                    {lightbox.index < lbList.length - 1 && (
                        <button type="button" className="absolute right-3 text-white p-2" aria-label="Siguiente" onClick={(e) => { e.stopPropagation(); setLightbox(l => ({ ...l, index: l.index + 1 })); }}><ChevronRight className="w-9 h-9" /></button>
                    )}
                    <span className="absolute bottom-4 text-white text-sm">{lightbox.index + 1} / {lbList.length}</span>
                </div>
            )}
        </div>
    );
};

export default BibliotecaAutos;

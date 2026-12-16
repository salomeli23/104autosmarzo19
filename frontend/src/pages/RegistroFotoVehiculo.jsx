import React, { useCallback, useEffect, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { vehiclePhotoAPI } from '../lib/api';
import { readPlateFromPhoto } from '../lib/plateOcr';
import { Card, CardContent } from '../components/ui/card';
import { Button } from '../components/ui/button';
import { Input } from '../components/ui/input';
import { Label } from '../components/ui/label';
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogDescription } from '../components/ui/dialog';
import { toast } from 'sonner';
import { Camera, Loader2, ScanLine, Link2, AlertTriangle, CheckCircle2, RotateCcw, Save, ArrowRight } from 'lucide-react';

const STATUS_LABELS = {
    agendado: 'Agendado', ingresado: 'Ingresado', en_revision: 'Revisión 360° lista', en_corte: 'En corte',
    asignado: 'Asignado a técnico', en_proceso: 'En instalación', en_calidad: 'En control de calidad',
    servicio_completado: 'Servicio completado', terminado_pagado: 'Pagado', entregado: 'Entregado',
};

// Reduce la foto en el celular antes de enviarla (máx. 1600 px, JPEG)
const resizePhoto = (file) => new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onerror = reject;
    reader.onload = () => {
        const img = new Image();
        img.onerror = reject;
        img.onload = () => {
            const max = 1600;
            const k = Math.min(1, max / Math.max(img.width, img.height));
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

const fmtWhen = (iso) => iso ? new Date(iso).toLocaleString('es-CO', { timeZone: 'America/Bogota', day: '2-digit', month: 'short', hour: 'numeric', minute: '2-digit' }) : '';

// La placa ya tiene fotos: es el mismo auto, no se crea otro
const RegisteredBox = ({ registered }) => registered ? (
    <div className="rounded-lg border border-sky-500/40 bg-sky-500/10 p-3 text-sm text-sky-300" data-testid="plate-registered">
        Vehículo ya registrado: {registered.photos} foto(s), la última el {fmtWhen(registered.last_at)}{registered.last_by ? ` por ${registered.last_by}` : ''}. La foto se agrega a ese mismo vehículo con su fecha y hora.
    </div>
) : null;

const MatchBox = ({ match, plate }) => match ? (
    <div className="rounded-lg border border-emerald-500/40 bg-emerald-500/10 p-3 text-sm space-y-1" data-testid="plate-match">
        <p className="font-semibold text-emerald-400 flex items-center gap-1.5"><Link2 className="w-4 h-4" /> Servicio de hoy: las fotos se vinculan a su 360°</p>
        <p><span className="font-mono font-bold">{match.plate}</span> · {[match.brand, match.model].filter(Boolean).join(' ')}</p>
        <p className="text-muted-foreground">{match.client_name} · {STATUS_LABELS[match.status] || match.status} · {match.date}</p>
        <p className="text-muted-foreground">{match.photos_360} foto(s) en su Revisión 360°</p>
    </div>
) : plate ? (
    <div className="rounded-lg border border-amber-500/40 bg-amber-500/10 p-3 text-sm text-amber-400 flex gap-2" data-testid="plate-no-match">
        <AlertTriangle className="w-4 h-4 shrink-0 mt-0.5" />
        No hay un servicio de hoy con la placa {plate}. La foto queda registrada con la placa y se vincula sola si hoy se agenda o ingresa ese vehículo.
    </div>
) : null;

// Formatos de placa en Colombia: carro ABC123, moto ABC12D
const PLATE_OK = /^[A-Z]{3}\d{3}$|^[A-Z]{3}\d{2}[A-Z]$/;

export const RegistroFotoVehiculo = () => {
    const fileRef = useRef(null);
    const [photo, setPhoto] = useState(null);
    const [reading, setReading] = useState(false);
    const [read, setRead] = useState(null); // { plate, confianza, marca, color }
    const [plate, setPlate] = useState('');
    const [match, setMatch] = useState(null);
    const [registered, setRegistered] = useState(null);
    const [checking, setChecking] = useState(false);
    const [notes, setNotes] = useState('');
    const [saving, setSaving] = useState(false);
    const [records, setRecords] = useState([]);
    const [saved, setSaved] = useState(null); // último registro guardado: { id, plate, linked, match }
    const [ask, setAsk] = useState(null); // { reason, value }: pregunta la placa cuando no se leyó bien
    const [confirmed, setConfirmed] = useState(false);
    const navigate = useNavigate();

    const loadRecords = useCallback(async () => {
        try {
            const res = await vehiclePhotoAPI.listPhotos();
            setRecords(res.data || []);
        } catch { /* el aviso amable lo muestra la app */ }
    }, []);
    useEffect(() => { loadRecords(); }, [loadRecords]);

    const reset = () => {
        setPhoto(null); setRead(null); setPlate(''); setMatch(null); setNotes(''); setConfirmed(false); setAsk(null);
        if (fileRef.current) fileRef.current.value = '';
    };

    const onFile = async (e) => {
        const file = e.target.files?.[0];
        if (!file) return;
        let dataUrl;
        try {
            dataUrl = await resizePhoto(file);
        } catch {
            toast.error('No se pudo abrir la foto');
            return;
        }
        setPhoto(dataUrl); setRead(null); setPlate(''); setMatch(null); setRegistered(null); setConfirmed(false); setAsk(null);
        setReading(true);
        try {
            // 1) Lector dentro del celular o la tablet (gratis, sin claves)
            let result = null;
            try {
                const local = await readPlateFromPhoto(dataUrl);
                if (local.plate) {
                    const m = await vehiclePhotoAPI.plateMatch(local.plate).catch(() => null);
                    result = { ...local, match: m?.data?.match || null, registered: m?.data?.registered || null };
                }
            } catch { /* si el lector no carga, se intenta en el servidor */ }
            // 2) Si no la leyó, lector del servidor (solo si está configurado)
            if (!result) {
                try {
                    const res = await vehiclePhotoAPI.readPlate(dataUrl);
                    if (res.data.plate) result = res.data;
                } catch { /* sin lector en el servidor: se escribe a mano */ }
            }
            setRead(result || { plate: null });
            setPlate(result?.plate || '');
            setMatch(result?.match || null);
            setRegistered(result?.registered || null);
            // Si no la leyó, o no está segura, o no tiene forma de placa: se le pregunta a la persona
            if (!result?.plate) setAsk({ reason: 'none', value: '' });
            else if (result.confianza !== 'alta' || !PLATE_OK.test(result.plate)) setAsk({ reason: 'unsure', value: result.plate });
            else { setConfirmed(true); toast.success(`Placa leída: ${result.plate}`); }
        } finally {
            setReading(false);
        }
    };

    // Si se corrige la placa a mano, se vuelve a buscar el vehículo
    useEffect(() => {
        const p = plate.replace(/[^A-Z0-9]/g, '');
        if (!photo || p.length < 5 || (read && p === read.plate)) return undefined;
        const t = setTimeout(async () => {
            setChecking(true);
            try {
                const res = await vehiclePhotoAPI.plateMatch(p);
                setMatch(res.data.match || null);
                setRegistered(res.data.registered || null);
            } catch {
                setMatch(null);
                setRegistered(null);
            } finally {
                setChecking(false);
            }
        }, 500);
        return () => clearTimeout(t);
    }, [plate, photo, read]);

    const confirmAsk = () => {
        const v = (ask?.value || '').toUpperCase().replace(/[^A-Z0-9]/g, '');
        if (v.length < 5) { toast.error('Escribe la placa (ej: ABC123)'); return; }
        if (!PLATE_OK.test(v) && ask.reason !== 'format') {
            setAsk({ reason: 'format', value: v });
            return;
        }
        setPlate(v);
        setConfirmed(true);
        setAsk(null);
    };

    const save = async () => {
        const p = plate.replace(/[^A-Z0-9]/g, '');
        if (p.length < 5) { setAsk({ reason: 'none', value: '' }); return; }
        if (!confirmed || !PLATE_OK.test(p)) { setAsk({ reason: PLATE_OK.test(p) ? 'unsure' : 'format', value: p }); return; }
        setSaving(true);
        try {
            const res = await vehiclePhotoAPI.registerPhoto(photo, p, notes.trim() || null);
            toast.success(res.data.linked
                ? `Foto registrada y vinculada al servicio de hoy de ${p}`
                : `Foto registrada con la placa ${p}`);
            setSaved(res.data);
            reset();
            loadRecords();
        } catch (error) {
            const d = error.response?.data?.detail;
            toast.error(typeof d === 'string' ? d : 'No se pudo guardar el registro');
        } finally {
            setSaving(false);
        }
    };

    // Seguir con la Revisión 360° del mismo vehículo
    const continue360 = () => {
        if (!saved) return;
        const m = saved.match;
        if (m && m.status === 'ingresado' && !m.has_360) navigate(`/inspections?order=${m.order_id}`);
        else navigate(`/inspections?registro=${saved.id}`);
    };

    return (
        <div className="space-y-6" data-testid="registro-foto-page">
            <div>
                <h1 className="font-heading text-3xl font-bold flex items-center gap-2"><Camera className="w-7 h-7 text-primary" /> Registrar vehículo con foto</h1>
                <p className="text-muted-foreground mt-1">Toma una foto donde se vea la placa. La app la lee y, si el vehículo ya está en el sistema, agrega la foto a su Revisión 360°.</p>
            </div>

            <input ref={fileRef} type="file" accept="image/*" capture="environment" className="hidden" onChange={onFile} data-testid="vehicle-photo-input" />

            {saved && !photo && (
                <Card className="border-primary/40" data-testid="saved-card">
                    <CardContent className="p-4 flex flex-col sm:flex-row sm:items-center gap-3 justify-between">
                        <div className="text-sm">
                            <p className="font-semibold flex items-center gap-1.5"><CheckCircle2 className="w-4 h-4 text-emerald-400" /> Foto registrada · <span className="font-mono">{saved.plate}</span></p>
                            <p className="text-muted-foreground">
                                {saved.linked && saved.match
                                    ? `Vinculada al servicio de hoy (${STATUS_LABELS[saved.match.status] || saved.match.status}).`
                                    : 'Sin servicio de hoy por ahora: se vincula sola si hoy se agenda o ingresa.'}
                            </p>
                        </div>
                        <div className="flex gap-2">
                            {saved.match?.has_360 ? (
                                <span className="text-sm text-muted-foreground self-center">Este servicio ya tiene Revisión 360°.</span>
                            ) : (
                                <Button onClick={continue360} data-testid="continue-360-btn">
                                    <ScanLine className="w-4 h-4 mr-1.5" /> Seguir con la Revisión 360° <ArrowRight className="w-4 h-4 ml-1" />
                                </Button>
                            )}
                            <Button variant="ghost" onClick={() => setSaved(null)}>Cerrar</Button>
                        </div>
                    </CardContent>
                </Card>
            )}

            {!photo ? (
                <Card>
                    <CardContent className="p-8 flex flex-col items-center gap-4 text-center">
                        <div className="w-20 h-20 rounded-full bg-primary/15 flex items-center justify-center"><Camera className="w-10 h-10 text-primary" /></div>
                        <Button size="lg" className="gap-2" onClick={() => fileRef.current?.click()} data-testid="take-photo-btn">
                            <Camera className="w-5 h-5" /> Tomar foto del vehículo
                        </Button>
                        <p className="text-xs text-muted-foreground">Toma la foto de frente o de atrás, con la placa completa y sin reflejos.</p>
                    </CardContent>
                </Card>
            ) : (
                <Card>
                    <CardContent className="p-4 grid gap-4 md:grid-cols-2">
                        <img src={photo} alt="Foto del vehículo" className="w-full rounded-lg border object-contain max-h-80 bg-black/30" />
                        <div className="space-y-3">
                            {reading ? (
                                <div className="flex items-center gap-2 text-muted-foreground"><Loader2 className="w-5 h-5 animate-spin" /> Leyendo la placa… (la primera vez tarda un poco más)</div>
                            ) : (
                                <>
                                    <div className="space-y-1">
                                        <Label htmlFor="plate-input" className="flex items-center gap-1.5"><ScanLine className="w-4 h-4" /> Placa</Label>
                                        <Input id="plate-input" value={plate} maxLength={8}
                                            onChange={(e) => { setPlate(e.target.value.toUpperCase().replace(/[^A-Z0-9]/g, '')); setConfirmed(true); }}
                                            placeholder="ABC123" className="font-mono text-2xl tracking-widest h-12 uppercase" data-testid="plate-input" />
                                        {read && (
                                            <p className="text-xs text-muted-foreground">
                                                {read.plate ? `Leída con confianza ${read.confianza}` : 'No se leyó: escríbela'}
                                                {[read.marca, read.color].filter(Boolean).length ? ` · ${[read.marca, read.color].filter(Boolean).join(' · ')}` : ''}
                                                {read.plate ? '. Revísala y corrígela si hace falta.' : ''}
                                            </p>
                                        )}
                                    </div>
                                    {checking ? <p className="text-sm text-muted-foreground flex items-center gap-2"><Loader2 className="w-4 h-4 animate-spin" /> Buscando la placa…</p>
                                        : <><RegisteredBox registered={registered} /><MatchBox match={match} plate={plate.length >= 5 ? plate : null} /></>}
                                    <div className="space-y-1">
                                        <Label htmlFor="photo-notes">Nota (opcional)</Label>
                                        <Input id="photo-notes" value={notes} maxLength={300} onChange={(e) => setNotes(e.target.value)} placeholder="Ej: rayón en la puerta trasera" />
                                    </div>
                                    <div className="flex gap-2">
                                        <Button variant="outline" className="gap-2" onClick={() => fileRef.current?.click()} disabled={saving}>
                                            <RotateCcw className="w-4 h-4" /> Otra foto
                                        </Button>
                                        <Button className="flex-1 gap-2" onClick={save} disabled={saving || plate.length < 5} data-testid="save-photo-btn">
                                            {saving ? <Loader2 className="w-4 h-4 animate-spin" /> : <Save className="w-4 h-4" />}
                                            {match ? 'Registrar y vincular al 360°' : 'Registrar foto'}
                                        </Button>
                                    </div>
                                </>
                            )}
                        </div>
                    </CardContent>
                </Card>
            )}

            <div className="space-y-2">
                <h2 className="font-heading text-lg">Registrados hoy ({records.length})</h2>
                {records.length === 0 ? (
                    <p className="text-sm text-muted-foreground">Todavía no hay fotos registradas hoy.</p>
                ) : (
                    <div className="grid gap-3 grid-cols-2 sm:grid-cols-3 lg:grid-cols-5">
                        {records.map(r => (
                            <Card key={r.id} className="overflow-hidden">
                                {r.thumb && <img src={r.thumb} alt={r.plate} className="w-full h-24 object-cover" />}
                                <CardContent className="p-2 text-xs space-y-0.5">
                                    <p className="font-mono font-bold text-sm">{r.plate}</p>
                                    <p className={r.order_id ? 'text-emerald-400 flex items-center gap-1' : 'text-muted-foreground'}>
                                        {r.order_id ? <><CheckCircle2 className="w-3 h-3" /> Vinculada al 360°</> : 'Sin vehículo en el sistema'}
                                    </p>
                                    <p className="text-muted-foreground">{new Date(r.created_at).toLocaleTimeString('es-CO', { hour: 'numeric', minute: '2-digit' })} · {r.taken_by_name}</p>
                                </CardContent>
                            </Card>
                        ))}
                    </div>
                )}
            </div>
            <Dialog open={!!ask} onOpenChange={(v) => { if (!v) setAsk(null); }}>
                <DialogContent className="max-w-md" data-testid="plate-ask-dialog">
                    <DialogHeader>
                        <DialogTitle className="flex items-center gap-2"><ScanLine className="w-5 h-5 text-primary" />
                            {ask?.reason === 'none' ? 'No se pudo leer la placa' : ask?.reason === 'format' ? '¿La placa está bien escrita?' : '¿Esta es la placa?'}
                        </DialogTitle>
                        <DialogDescription>
                            {ask?.reason === 'none' && 'Mira la foto y escribe la placa del vehículo.'}
                            {ask?.reason === 'unsure' && 'La app no está segura de haberla leído bien. Compárala con la foto y corrígela si hace falta.'}
                            {ask?.reason === 'format' && `"${ask?.value}" no tiene la forma de una placa (ABC123 o ABC12D). Revísala; si es correcta, toca Confirmar otra vez.`}
                        </DialogDescription>
                    </DialogHeader>
                    {photo && <img src={photo} alt="Foto del vehículo" className="w-full max-h-56 object-contain rounded-md bg-black" />}
                    <Input
                        autoFocus
                        value={ask?.value || ''}
                        maxLength={8}
                        onChange={(e) => setAsk(a => ({ ...a, value: e.target.value.toUpperCase().replace(/[^A-Z0-9]/g, ''), reason: a.reason === 'format' ? 'unsure' : a.reason }))}
                        onKeyDown={(e) => { if (e.key === 'Enter') confirmAsk(); }}
                        placeholder="ABC123"
                        className="font-mono text-3xl tracking-widest h-14 text-center uppercase"
                        data-testid="plate-ask-input"
                    />
                    <div className="flex gap-2">
                        <Button variant="outline" className="flex-1" onClick={() => { setAsk(null); fileRef.current?.click(); }}>
                            <RotateCcw className="w-4 h-4 mr-1.5" /> Otra foto
                        </Button>
                        <Button className="flex-1" onClick={confirmAsk} data-testid="plate-ask-confirm">
                            <CheckCircle2 className="w-4 h-4 mr-1.5" /> Confirmar placa
                        </Button>
                    </div>
                </DialogContent>
            </Dialog>
        </div>
    );
};

export default RegistroFotoVehiculo;

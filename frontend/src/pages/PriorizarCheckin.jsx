import React, { useCallback, useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { ordersAPI } from '../lib/api';
import { Card, CardContent } from '../components/ui/card';
import { Button } from '../components/ui/button';
import { Input } from '../components/ui/input';
import { Label } from '../components/ui/label';
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogDescription } from '../components/ui/dialog';
import { toast } from 'sonner';
import { Zap, Loader2, Lock, Search, RefreshCw, QrCode, CheckCircle2, Clock } from 'lucide-react';

// Fecha de hoy en Colombia (YYYY-MM-DD)
const todayCO = () => new Date(Date.now() - 5 * 3600 * 1000).toISOString().slice(0, 10);

/**
 * Priorizar check-in: el coordinador o el administrador autoriza con su PIN que una cita agendada
 * entre de inmediato, sin esperar la hora de su franja. Luego se sigue con el check-in normal.
 */
export const PriorizarCheckin = () => {
    const navigate = useNavigate();
    const [date, setDate] = useState(todayCO());
    const [orders, setOrders] = useState([]);
    const [loading, setLoading] = useState(true);
    const [query, setQuery] = useState('');
    const [target, setTarget] = useState(null); // { code, plate, client }
    const [pin, setPin] = useState('');
    const [reason, setReason] = useState('');
    const [busy, setBusy] = useState(false);

    const load = useCallback(async () => {
        setLoading(true);
        try {
            const res = await ordersAPI.getAll({ status: 'agendado', date });
            const rows = (res.data || []).slice().sort((a, b) => (a.scheduled_time || '').localeCompare(b.scheduled_time || ''));
            setOrders(rows);
        } catch {
            setOrders([]);
        } finally {
            setLoading(false);
        }
    }, [date]);
    useEffect(() => { load(); }, [load]);

    const q = query.trim().toUpperCase().replace(/[^A-Z0-9]/g, '');
    const shown = q ? orders.filter(o => `${o.plate || ''}${o.order_code || ''}`.toUpperCase().replace(/[^A-Z0-9]/g, '').includes(q)
        || (o.client_name || '').toUpperCase().includes(query.trim().toUpperCase())) : orders;

    const open = (o) => { setPin(''); setReason(''); setTarget({ code: o.order_code || o.plate, plate: o.plate, client: o.client_name }); };
    const openByCode = () => {
        if (!query.trim()) return;
        setPin(''); setReason(''); setTarget({ code: query.trim().toUpperCase(), plate: query.trim().toUpperCase() });
    };

    const submit = async (e) => {
        e?.preventDefault();
        if (pin.length < 4 || !target) return;
        setBusy(true);
        try {
            const res = await ordersAPI.prioritizeCheckin(target.code, pin, reason.trim() || null);
            const plate = res.data?.plate || target.plate;
            toast.success(`Check-in priorizado: ${plate} puede entrar ya`);
            setTarget(null);
            navigate(`/checkin?code=${encodeURIComponent(res.data?.order_code || plate)}`);
        } catch (error) {
            const d = error.response?.data?.detail;
            toast.error(typeof d === 'string' ? d : 'No se pudo priorizar el check-in');
            setPin('');
        } finally {
            setBusy(false);
        }
    };

    return (
        <div className="space-y-6" data-testid="priorizar-checkin-page">
            <div>
                <h1 className="font-heading text-3xl font-bold flex items-center gap-2"><Zap className="w-7 h-7 text-orange-400" /> Priorizar check-in</h1>
                <p className="text-muted-foreground mt-1">Autoriza con tu PIN que una cita entre de inmediato, sin esperar la hora de su franja.</p>
            </div>

            <Card>
                <CardContent className="p-4 flex flex-col sm:flex-row gap-3 sm:items-end">
                    <div className="space-y-1">
                        <Label htmlFor="prio-date">Fecha</Label>
                        <Input id="prio-date" type="date" value={date} onChange={(e) => setDate(e.target.value || todayCO())} className="w-44" />
                    </div>
                    <div className="space-y-1 flex-1">
                        <Label htmlFor="prio-search">Placa, código o cliente</Label>
                        <div className="relative">
                            <Search className="w-4 h-4 absolute left-3 top-1/2 -translate-y-1/2 text-muted-foreground" />
                            <Input id="prio-search" value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Ej: ABC123"
                                className="pl-9" data-testid="prio-search" onKeyDown={(e) => e.key === 'Enter' && shown.length === 0 && openByCode()} />
                        </div>
                    </div>
                    <Button variant="outline" onClick={load} className="gap-2"><RefreshCw className={`w-4 h-4 ${loading ? 'animate-spin' : ''}`} /> Actualizar</Button>
                </CardContent>
            </Card>

            {loading ? (
                <div className="flex justify-center py-10"><Loader2 className="w-6 h-6 animate-spin text-primary" /></div>
            ) : shown.length === 0 ? (
                <Card><CardContent className="p-8 text-center space-y-3">
                    <p className="text-muted-foreground">{q ? 'Esa placa no tiene cita por ingresar en esta fecha.' : 'No hay citas por ingresar en esta fecha.'}</p>
                    {q && (
                        <Button onClick={openByCode} className="bg-orange-500 hover:bg-orange-600 text-white gap-2">
                            <Zap className="w-4 h-4" /> Priorizar {query.trim().toUpperCase()} (busca su próxima cita)
                        </Button>
                    )}
                </CardContent></Card>
            ) : (
                <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
                    {shown.map(o => (
                        <Card key={o.id} className={o.checkin_prioritized ? 'border-orange-500/50' : ''} data-testid={`prio-card-${o.plate}`}>
                            <CardContent className="p-4 space-y-3">
                                <div className="flex items-start justify-between gap-2">
                                    <div>
                                        <p className="font-mono text-xl font-bold">{o.plate}</p>
                                        <p className="text-sm text-muted-foreground">{[o.brand, o.model].filter(Boolean).join(' ')}</p>
                                        <p className="text-sm">{o.client_name}</p>
                                    </div>
                                    <span className="inline-flex items-center gap-1 rounded-full bg-muted px-2 py-0.5 text-xs font-mono">
                                        <Clock className="w-3 h-3" /> {o.scheduled_time || '—'}
                                    </span>
                                </div>
                                {o.checkin_prioritized ? (
                                    <div className="space-y-2">
                                        <p className="text-xs text-orange-400 flex items-center gap-1">
                                            <CheckCircle2 className="w-3.5 h-3.5" /> Priorizado por {o.checkin_prioritized_by_name || '—'}
                                            {o.checkin_prioritized_reason ? ` · ${o.checkin_prioritized_reason}` : ''}
                                        </p>
                                        <Button variant="outline" className="w-full gap-2" onClick={() => navigate(`/checkin?code=${encodeURIComponent(o.order_code || o.plate)}`)}>
                                            <QrCode className="w-4 h-4" /> Hacer check-in
                                        </Button>
                                    </div>
                                ) : (
                                    <Button className="w-full bg-orange-500 hover:bg-orange-600 text-white gap-2" onClick={() => open(o)} data-testid={`prio-btn-${o.plate}`}>
                                        <Zap className="w-4 h-4" /> Priorizar entrada inmediata
                                    </Button>
                                )}
                            </CardContent>
                        </Card>
                    ))}
                </div>
            )}

            <Dialog open={!!target} onOpenChange={(v) => !v && !busy && setTarget(null)}>
                <DialogContent className="max-w-sm" data-testid="prioritize-checkin-dialog">
                    <DialogHeader>
                        <DialogTitle className="flex items-center gap-2"><Zap className="w-5 h-5 text-orange-400" /> Priorizar {target?.plate}</DialogTitle>
                        <DialogDescription>
                            {target?.client ? `${target.client} · ` : ''}El vehículo entra de inmediato. Queda registrado quién lo autorizó.
                        </DialogDescription>
                    </DialogHeader>
                    <form onSubmit={submit} className="space-y-3">
                        <div className="space-y-1">
                            <Label htmlFor="prio-reason2">Motivo (opcional)</Label>
                            <Input id="prio-reason2" value={reason} maxLength={200} onChange={(e) => setReason(e.target.value)}
                                placeholder="Ej: el cliente llegó temprano y hay bahía libre" />
                        </div>
                        <div className="space-y-1">
                            <Label htmlFor="prio-pin2" className="flex items-center gap-1"><Lock className="w-3.5 h-3.5" /> Tu PIN</Label>
                            <Input id="prio-pin2" type="password" inputMode="numeric" autoComplete="off" autoFocus maxLength={10} value={pin}
                                onChange={(e) => setPin(e.target.value.replace(/\D/g, '').slice(0, 10))} placeholder="•••••"
                                className="font-mono text-xl tracking-[0.5em] text-center h-12" data-testid="prio-pin" />
                        </div>
                        <Button type="submit" className="w-full bg-orange-500 hover:bg-orange-600 text-white" disabled={busy || pin.length < 4} data-testid="prio-submit">
                            {busy ? <Loader2 className="w-4 h-4 animate-spin" /> : 'Autorizar y hacer check-in'}
                        </Button>
                    </form>
                </DialogContent>
            </Dialog>
        </div>
    );
};

export default PriorizarCheckin;

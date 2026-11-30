import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { managementAPI, paymentsAPI } from '../lib/api';
import { Card, CardContent } from '../components/ui/card';
import { Button } from '../components/ui/button';
import { Input } from '../components/ui/input';
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogDescription } from '../components/ui/dialog';
import { PlateBadge } from '../components/PlateBadge';
import { ConfirmPinDialog } from '../components/ConfirmPinDialog';
import { PaymentMethodLogo, paymentMethodLabel } from '../components/PaymentMethodPicker';
import { formatCurrency } from '../lib/utils';
import { toast } from 'sonner';
import {
    ClipboardCheck, RefreshCw, Loader2, CheckCircle2, Clock, XCircle, Download, Search, FileText, Undo2, CheckCheck, Trash2, GraduationCap,
} from 'lucide-react';

// Fechas locales (AAAA-MM-DD)
const ymd = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
const addDays = (d, n) => { const x = new Date(d); x.setDate(x.getDate() + n); return x; };
const monday = (d) => addDays(d, -((d.getDay() + 6) % 7));
const PRESETS = [
    { id: 'hoy', label: 'Hoy', range: () => { const t = new Date(); return [ymd(t), ymd(t)]; } },
    { id: 'ayer', label: 'Ayer', range: () => { const t = addDays(new Date(), -1); return [ymd(t), ymd(t)]; } },
    { id: 'semana', label: 'Esta semana', range: () => { const m = monday(new Date()); return [ymd(m), ymd(addDays(m, 5))]; } },
    { id: 'semana_pasada', label: 'Semana pasada', range: () => { const m = addDays(monday(new Date()), -7); return [ymd(m), ymd(addDays(m, 5))]; } },
    { id: 'mes', label: 'Este mes', range: () => { const t = new Date(); return [ymd(new Date(t.getFullYear(), t.getMonth(), 1)), ymd(t)]; } },
];
const dayLabel = (s) => new Date(`${s}T12:00:00`).toLocaleDateString('es-CO', { weekday: 'short', day: 'numeric', month: 'short' });
const shortDay = (s) => new Date(`${s}T12:00:00`).toLocaleDateString('es-CO', { day: '2-digit', month: '2-digit' });

// Color de cada método (barras y celdas)
const METHOD_COLORS = {
    efectivo: '#22c55e', bancolombia: '#facc15', breb: '#a855f7', nequi: '#ec4899', daviplata: '#ef4444', davivienda: '#b91c1c',
    tarjeta_credito: '#3b82f6', tarjeta_debito: '#06b6d4', tarjeta: '#0ea5e9', transferencia: '#f97316', otro: '#94a3b8',
};
const colorOf = (m) => METHOD_COLORS[m] || METHOD_COLORS.otro;
const REVIEW = {
    confirmado: { label: 'Confirmado', icon: CheckCircle2, cls: 'text-emerald-400', cell: 'bg-emerald-500/20 text-emerald-200' },
    pendiente: { label: 'Por confirmar', icon: Clock, cls: 'text-amber-400', cell: 'bg-amber-500/10 text-amber-100' },
    rechazado: { label: 'Rechazado', icon: XCircle, cls: 'text-red-400', cell: 'bg-red-500/20 text-red-200' },
};
const money = (v) => (v ? formatCurrency(v) : '—');

const Kpi = ({ label, value, sub, tone = '' }) => (
    <Card><CardContent className="p-3">
        <p className="text-[10px] uppercase tracking-wide text-muted-foreground">{label}</p>
        <p className={`font-mono text-lg md:text-xl font-bold ${tone}`}>{value}</p>
        {sub && <p className="text-[11px] text-muted-foreground">{sub}</p>}
    </CardContent></Card>
);

/** Gerencia: consolidación de servicios. Los pagos recibidos por tipo de pago y su confirmación. */
export const Consolidacion = () => {
    const [preset, setPreset] = useState('hoy');
    const [[from, to], setRange] = useState(PRESETS[0].range());
    const [data, setData] = useState(null);
    const [loading, setLoading] = useState(true);
    const [q, setQ] = useState('');
    const [methodFilter, setMethodFilter] = useState('');
    const [statusFilter, setStatusFilter] = useState('');
    const [detail, setDetail] = useState(null); // fila abierta
    const [busy, setBusy] = useState('');
    const [rejecting, setRejecting] = useState(null);
    const [note, setNote] = useState('');
    const [pinAsk, setPinAsk] = useState(null); // { text, payments }

    const load = useCallback(async () => {
        setLoading(true);
        try {
            const { data: d } = await managementAPI.consolidation({ date_from: from, date_to: to });
            setData(d);
            setDetail(prev => (prev ? d.rows.find(r => r.order_id === prev.order_id) || null : null));
        } catch (e) {
            toast.error(e.response?.data?.detail || 'No se pudo cargar la consolidación');
        } finally {
            setLoading(false);
        }
    }, [from, to]);
    useEffect(() => { load(); }, [load]);

    const pickPreset = (p) => { setPreset(p.id); setRange(p.range()); };
    const methodsSorted = useMemo(() => Object.entries(data?.methods || {}).sort((a, b) => b[1].amount - a[1].amount), [data]);
    const methodCols = methodsSorted.map(([m]) => m);
    const rows = useMemo(() => {
        const rx = q.trim().toLowerCase();
        return (data?.rows || []).filter(r =>
            (!rx || [r.plate, r.brand, r.model, r.client_name, r.order_code, ...r.payments.map(p => p.reference)].some(v => String(v || '').toLowerCase().includes(rx)))
            && (!methodFilter || r.by_method[methodFilter])
            && (!statusFilter || r.payments.some(p => p.review_status === statusFilter)));
    }, [data, q, methodFilter, statusFilter]);
    const t = data?.totals;
    const confirmedPct = t?.paid ? Math.round((t.confirmado / t.paid) * 100) : 0;
    const maxDay = Math.max(1, ...(data?.days || []).map(d => d.total));

    const review = async (p, action, reason) => {
        if (action === 'confirmar') {
            setPinAsk({ text: `${p.plate || detail?.plate || ''} · ${paymentMethodLabel(p.method)} · ${formatCurrency(p.amount)}`, payments: [p] });
            return;
        }
        setBusy(p.id);
        try {
            await paymentsAPI.review(p.id, { action, note: reason || null });
            toast.success(action === 'confirmar' ? 'Pago confirmado' : action === 'rechazar' ? 'Pago rechazado' : 'Pago devuelto a por confirmar');
            setRejecting(null); setNote('');
            await load();
        } catch (e) {
            toast.error(e.response?.data?.detail || 'No se pudo actualizar el pago');
        } finally {
            setBusy('');
        }
    };
    const confirmAll = (r) => {
        const pending = r.payments.filter(p => p.review_status === 'pendiente');
        setPinAsk({ text: `${pending.length} pago(s) de ${r.plate} · ${formatCurrency(pending.reduce((s, p) => s + p.amount, 0))}`, payments: pending });
    };
    // Confirma con el PIN los pagos pedidos (si el PIN está mal, el diálogo sigue abierto)
    const confirmWithPin = async (pin) => {
        let done = 0;
        try {
            for (const p of pinAsk.payments) {
                await paymentsAPI.review(p.id, { action: 'confirmar', pin });
                done += 1;
            }
            toast.success(done === 1 ? 'Pago confirmado' : `${done} pagos confirmados`);
            setPinAsk(null);
            await load();
        } catch (e) {
            toast.error(e.response?.data?.detail || 'No se pudo confirmar');
            if (done) load();
            throw e;
        }
    };
    const openReceipt = async (p) => {
        try {
            const res = await paymentsAPI.receipt(p.id);
            window.open(URL.createObjectURL(res.data), '_blank', 'noopener');
        } catch {
            toast.error('No se pudo abrir el comprobante');
        }
    };
    // Capacitación: carga los 10 servicios de PRUEBA con pagos de hoy
    const loadTests = async () => {
        setBusy('load');
        try {
            const { data: d } = await managementAPI.loadTestData();
            if (d.created) { toast.success(d.message); pickPreset(PRESETS[0]); } else toast.message(d.message);
            await load();
        } catch (e) {
            toast.error(e.response?.data?.detail || 'No se pudieron cargar los datos de prueba');
        } finally {
            setBusy('');
        }
    };
    const removeTests = async () => {
        if (!window.confirm('¿Quitar los 10 servicios de PRUEBA y sus pagos?')) return;
        setBusy('tests');
        try {
            const { data: d } = await managementAPI.removeTestData();
            toast.success(d.message);
            await load();
        } catch (e) {
            toast.error(e.response?.data?.detail || 'No se pudieron quitar');
        } finally {
            setBusy('');
        }
    };
    const exportCsv = () => {
        const head = ['#', 'Fecha', 'Marca', 'Modelo', 'Placa', 'Orden', 'Cliente', ...methodCols.map(paymentMethodLabel), 'Total pagado',
            'Valor servicio', 'IVA', 'PPF', 'Polarizado y otros', 'Cuenta', 'Recibo / referencia', 'Estado'];
        const lines = rows.map(r => [r.n, r.day, r.brand, r.model, r.plate, r.order_code, r.client_name, ...methodCols.map(m => r.by_method[m] || 0),
            r.paid, r.order_total, r.iva, r.ppf, r.polarizado, r.payments.map(p => paymentMethodLabel(p.method)).join(' / '),
            r.payments.map(p => p.reference || '').filter(Boolean).join(' / '), REVIEW[r.review]?.label]);
        const csv = [head, ...lines].map(l => l.map(v => `"${String(v ?? '').replace(/"/g, '""')}"`).join(';')).join('\n');
        const a = document.createElement('a');
        a.href = URL.createObjectURL(new Blob([`﻿${csv}`], { type: 'text/csv;charset=utf-8' }));
        a.download = `consolidacion_${from}_${to}.csv`;
        a.click();
    };

    return (
        <div className="space-y-5" data-testid="consolidacion-page">
            <div className="flex items-start justify-between gap-3 flex-wrap">
                <div>
                    <h1 className="font-heading text-3xl md:text-4xl flex items-center gap-2"><ClipboardCheck className="w-8 h-8 text-primary" /> Consolidación de servicios</h1>
                    <p className="text-muted-foreground">Pagos recibidos por tipo de pago. Confirma cada uno cuando lo veas en la cuenta.</p>
                </div>
                <div className="flex gap-2 flex-wrap">
                    <Button variant="outline" className="border-sky-500/40 text-sky-300" onClick={loadTests} disabled={busy === 'load'} data-testid="cargar-pruebas">
                        {busy === 'load' ? <Loader2 className="w-4 h-4 mr-2 animate-spin" /> : <GraduationCap className="w-4 h-4 mr-2" />} Cargar datos de prueba para capacitación
                    </Button>
                    {data?.has_test && (
                        <Button variant="outline" className="border-red-500/40 text-red-400" onClick={removeTests} disabled={busy === 'tests'} data-testid="quitar-pruebas">
                            {busy === 'tests' ? <Loader2 className="w-4 h-4 mr-2 animate-spin" /> : <Trash2 className="w-4 h-4 mr-2" />} Quitar pruebas
                        </Button>
                    )}
                    <Button variant="outline" onClick={exportCsv} disabled={!rows.length}><Download className="w-4 h-4 mr-2" /> Excel (CSV)</Button>
                    <Button variant="outline" onClick={load} disabled={loading}><RefreshCw className={`w-4 h-4 mr-2 ${loading ? 'animate-spin' : ''}`} /> Actualizar</Button>
                </div>
            </div>

            {/* Periodo */}
            <div className="flex flex-wrap items-center gap-2" data-testid="consolidacion-periodo">
                {PRESETS.map(p => (
                    <button key={p.id} type="button" onClick={() => pickPreset(p)}
                        className={`px-3 py-1.5 rounded-full border text-sm ${preset === p.id ? 'border-primary bg-primary/15 text-primary' : 'border-border hover:border-primary/50'}`}>
                        {p.label}
                    </button>
                ))}
                <div className="flex items-center gap-1 text-sm">
                    <Input type="date" value={from} max={to} onChange={(e) => { setPreset(''); setRange([e.target.value, to]); }} className="h-8 w-[150px]" />
                    <span className="text-muted-foreground">a</span>
                    <Input type="date" value={to} min={from} onChange={(e) => { setPreset(''); setRange([from, e.target.value]); }} className="h-8 w-[150px]" />
                </div>
            </div>

            {loading && !data ? (
                <div className="flex justify-center py-16"><Loader2 className="w-8 h-8 animate-spin" /></div>
            ) : data && (
                <>
                    {/* Resumen */}
                    <div className="grid grid-cols-2 lg:grid-cols-5 gap-3" data-testid="consolidacion-kpis">
                        <Kpi label="Total recibido" value={formatCurrency(t.paid)} sub={`${t.payments} pago(s) · ${t.orders} servicio(s)`} tone="text-primary" />
                        <Kpi label="Confirmado" value={formatCurrency(t.confirmado)} sub={`${confirmedPct}% del total`} tone="text-emerald-400" />
                        <Kpi label="Por confirmar" value={formatCurrency(t.pendiente)} tone="text-amber-400" />
                        <Kpi label="Rechazado" value={formatCurrency(t.rechazado)} tone={t.rechazado ? 'text-red-400' : ''} />
                        <Kpi label="IVA de los servicios" value={formatCurrency(t.iva)} sub={`PPF ${formatCurrency(t.ppf)} · Polarizado y otros ${formatCurrency(t.polarizado)}`} />
                    </div>
                    <div className="h-2 rounded-full bg-muted overflow-hidden flex" title={`${confirmedPct}% confirmado`}>
                        <div className="bg-emerald-500" style={{ width: `${t.paid ? (t.confirmado / t.paid) * 100 : 0}%` }} />
                        <div className="bg-amber-500/70" style={{ width: `${t.paid ? (t.pendiente / t.paid) * 100 : 0}%` }} />
                        <div className="bg-red-500" style={{ width: `${t.paid ? (t.rechazado / t.paid) * 100 : 0}%` }} />
                    </div>

                    {/* Por tipo de pago */}
                    {methodsSorted.length > 0 && (
                        <div className="grid grid-cols-2 md:grid-cols-3 xl:grid-cols-4 gap-3" data-testid="consolidacion-metodos">
                            {methodsSorted.map(([m, v]) => {
                                const pct = v.amount ? Math.round((v.confirmado / v.amount) * 100) : 0;
                                const active = methodFilter === m;
                                return (
                                    <button key={m} type="button" onClick={() => setMethodFilter(active ? '' : m)} data-testid={`metodo-${m}`}
                                        className={`text-left rounded-xl border p-3 transition-colors ${active ? 'border-primary bg-primary/10' : 'hover:border-primary/40 bg-card'}`}>
                                        <div className="flex items-center gap-2">
                                            <PaymentMethodLogo method={m} />
                                            <span className="text-sm font-medium">{paymentMethodLabel(m)}</span>
                                            <span className="ml-auto text-xs text-muted-foreground">{v.count}</span>
                                        </div>
                                        <p className="font-mono text-lg font-bold mt-1">{formatCurrency(v.amount)}</p>
                                        <div className="h-1.5 rounded-full bg-muted overflow-hidden mt-1.5">
                                            <div className="h-full" style={{ width: `${pct}%`, background: colorOf(m) }} />
                                        </div>
                                        <p className="text-[11px] text-muted-foreground mt-1">
                                            <span className="text-emerald-400">{pct}% confirmado</span>
                                            {v.pendiente > 0 && <> · <span className="text-amber-400">{formatCurrency(v.pendiente)} por confirmar</span></>}
                                            {v.rechazado > 0 && <> · <span className="text-red-400">{formatCurrency(v.rechazado)} rechazado</span></>}
                                        </p>
                                    </button>
                                );
                            })}
                        </div>
                    )}

                    {/* Por día */}
                    {data.days.length > 1 && (
                        <Card><CardContent className="p-4 space-y-2" data-testid="consolidacion-dias">
                            <p className="text-sm font-semibold">Recibido por día</p>
                            {data.days.map(d => (
                                <div key={d.day} className="grid grid-cols-[88px_1fr_120px] items-center gap-2 text-xs">
                                    <span className="text-muted-foreground capitalize">{dayLabel(d.day)}</span>
                                    <div className="h-4 rounded bg-muted/40 overflow-hidden flex" style={{ width: `${(d.total / maxDay) * 100}%` }}>
                                        {methodCols.filter(m => d.by_method[m]).map(m => (
                                            <div key={m} title={`${paymentMethodLabel(m)}: ${formatCurrency(d.by_method[m])}`}
                                                style={{ width: `${(d.by_method[m] / d.total) * 100}%`, background: colorOf(m) }} />
                                        ))}
                                    </div>
                                    <span className="font-mono text-right">{formatCurrency(d.total)}</span>
                                </div>
                            ))}
                            <div className="flex flex-wrap gap-3 pt-1">
                                {methodCols.map(m => <span key={m} className="text-[11px] flex items-center gap-1"><span className="w-2.5 h-2.5 rounded-sm" style={{ background: colorOf(m) }} />{paymentMethodLabel(m)}</span>)}
                            </div>
                        </CardContent></Card>
                    )}

                    {/* Filtros de la tabla */}
                    <div className="flex flex-wrap items-center gap-2">
                        <div className="relative">
                            <Search className="w-4 h-4 absolute left-2 top-2 text-muted-foreground" />
                            <Input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Placa, cliente, orden o recibo" className="h-8 pl-8 w-64" />
                        </div>
                        {[['', 'Todos'], ['pendiente', 'Por confirmar'], ['confirmado', 'Confirmados'], ['rechazado', 'Rechazados']].map(([k, l]) => (
                            <button key={k} type="button" onClick={() => setStatusFilter(k)} data-testid={`estado-${k || 'todos'}`}
                                className={`px-3 py-1 rounded-full border text-xs ${statusFilter === k ? 'border-primary bg-primary/15 text-primary' : 'border-border'}`}>{l}</button>
                        ))}
                        {methodFilter && <button type="button" onClick={() => setMethodFilter('')} className="text-xs text-primary underline">Quitar filtro {paymentMethodLabel(methodFilter)}</button>}
                        <span className="ml-auto text-xs text-muted-foreground">{rows.length} servicio(s)</span>
                    </div>

                    {/* Tabla tipo Excel */}
                    {rows.length === 0 ? (
                        <p className="text-center py-12 text-muted-foreground">No hay pagos en este periodo.</p>
                    ) : (
                        <div className="rounded-xl border overflow-x-auto" data-testid="consolidacion-tabla">
                            <table className="w-full text-xs whitespace-nowrap">
                                <thead className="bg-muted/60 sticky top-0">
                                    <tr className="text-left">
                                        <th className="px-2 py-2">#</th>
                                        <th className="px-2 py-2">Fecha</th>
                                        <th className="px-2 py-2">Marca</th>
                                        <th className="px-2 py-2">Placa</th>
                                        {methodCols.map(m => (
                                            <th key={m} className="px-2 py-2 text-right" style={{ borderBottom: `3px solid ${colorOf(m)}` }}>{paymentMethodLabel(m)}</th>
                                        ))}
                                        <th className="px-2 py-2 text-right">Total</th>
                                        <th className="px-2 py-2 text-right">IVA</th>
                                        <th className="px-2 py-2 text-right">PPF</th>
                                        <th className="px-2 py-2 text-right">Polarizado</th>
                                        <th className="px-2 py-2">Recibo</th>
                                        <th className="px-2 py-2">Estado</th>
                                    </tr>
                                </thead>
                                <tbody>
                                    {rows.map(r => {
                                        const RV = REVIEW[r.review];
                                        return (
                                            <tr key={r.order_id || r.n} onClick={() => setDetail(r)} className="border-t hover:bg-muted/40 cursor-pointer" data-testid={`fila-${r.plate}`}>
                                                <td className="px-2 py-1.5 text-muted-foreground">{r.n}</td>
                                                <td className="px-2 py-1.5">{shortDay(r.day)}</td>
                                                <td className="px-2 py-1.5 max-w-[160px] truncate">{[r.brand, r.model].filter(Boolean).join(' ')}</td>
                                                <td className="px-2 py-1.5 font-mono font-semibold">{r.plate}{r.is_test && <span className="ml-1 text-[9px] px-1 rounded bg-red-500/20 text-red-300 font-sans">PRUEBA</span>}</td>
                                                {methodCols.map(m => {
                                                    const ps = r.payments.filter(p => p.method === m);
                                                    const st = ps.some(p => p.review_status === 'rechazado') ? 'rechazado' : ps.length && ps.every(p => p.review_status === 'confirmado') ? 'confirmado' : 'pendiente';
                                                    return <td key={m} className={`px-2 py-1.5 text-right font-mono ${r.by_method[m] ? REVIEW[st].cell : ''}`}>{r.by_method[m] ? formatCurrency(r.by_method[m]) : ''}</td>;
                                                })}
                                                <td className="px-2 py-1.5 text-right font-mono font-semibold">{formatCurrency(r.paid)}</td>
                                                <td className="px-2 py-1.5 text-right font-mono text-muted-foreground">{money(r.iva)}</td>
                                                <td className="px-2 py-1.5 text-right font-mono text-muted-foreground">{money(r.ppf)}</td>
                                                <td className="px-2 py-1.5 text-right font-mono text-muted-foreground">{money(r.polarizado)}</td>
                                                <td className="px-2 py-1.5 font-mono">{r.payments.map(p => p.reference).filter(Boolean).join(', ') || '—'}</td>
                                                <td className={`px-2 py-1.5 ${RV.cls}`}><span className="flex items-center gap-1"><RV.icon className="w-3.5 h-3.5" />{RV.label}</span></td>
                                            </tr>
                                        );
                                    })}
                                </tbody>
                                <tfoot className="bg-muted/60 font-semibold">
                                    <tr className="border-t-2">
                                        <td className="px-2 py-2" colSpan={4}>Totales</td>
                                        {methodCols.map(m => <td key={m} className="px-2 py-2 text-right font-mono">{formatCurrency(rows.reduce((s, r) => s + (r.by_method[m] || 0), 0))}</td>)}
                                        <td className="px-2 py-2 text-right font-mono">{formatCurrency(rows.reduce((s, r) => s + r.paid, 0))}</td>
                                        <td className="px-2 py-2 text-right font-mono">{formatCurrency(rows.reduce((s, r) => s + r.iva, 0))}</td>
                                        <td className="px-2 py-2 text-right font-mono">{formatCurrency(rows.reduce((s, r) => s + r.ppf, 0))}</td>
                                        <td className="px-2 py-2 text-right font-mono">{formatCurrency(rows.reduce((s, r) => s + r.polarizado, 0))}</td>
                                        <td colSpan={2} />
                                    </tr>
                                </tfoot>
                            </table>
                        </div>
                    )}
                    <p className="text-[11px] text-muted-foreground flex flex-wrap gap-3">
                        <span className="flex items-center gap-1"><span className="w-3 h-3 rounded-sm bg-emerald-500/40" /> Confirmado</span>
                        <span className="flex items-center gap-1"><span className="w-3 h-3 rounded-sm bg-amber-500/30" /> Por confirmar</span>
                        <span className="flex items-center gap-1"><span className="w-3 h-3 rounded-sm bg-red-500/40" /> Rechazado</span>
                        <span>Toca una fila para ver los pagos, el comprobante y confirmarlos.</span>
                    </p>
                </>
            )}

            <ConfirmPinDialog open={pinAsk?.text} onSubmit={confirmWithPin} onClose={() => setPinAsk(null)} />

            {/* Detalle de un servicio: sus pagos y la confirmación */}
            <Dialog open={!!detail} onOpenChange={(v) => { if (!v) { setDetail(null); setRejecting(null); setNote(''); } }}>
                <DialogContent className="max-w-lg max-h-[90vh] overflow-y-auto" data-testid="consolidacion-detalle">
                    {detail && (
                        <>
                            <DialogHeader>
                                <DialogTitle className="flex items-center gap-2 flex-wrap"><PlateBadge plate={detail.plate} size="md" /> {[detail.brand, detail.model].filter(Boolean).join(' ')}</DialogTitle>
                                <DialogDescription>
                                    {detail.client_name} · Orden {detail.order_code}{detail.advisor ? ` · Asesor: ${detail.advisor}` : ''}
                                </DialogDescription>
                            </DialogHeader>
                            <div className="grid grid-cols-2 gap-2 text-xs">
                                <div className="rounded border p-2"><p className="text-muted-foreground">Valor del servicio</p><p className="font-mono font-semibold">{formatCurrency(detail.order_total)}</p></div>
                                <div className="rounded border p-2"><p className="text-muted-foreground">Pagado en el periodo</p><p className="font-mono font-semibold text-primary">{formatCurrency(detail.paid)}</p></div>
                                <div className="rounded border p-2"><p className="text-muted-foreground">IVA</p><p className="font-mono">{money(detail.iva)}</p></div>
                                <div className="rounded border p-2"><p className="text-muted-foreground">Saldo pendiente</p><p className={`font-mono ${detail.balance > 0 ? 'text-amber-400' : ''}`}>{formatCurrency(detail.balance)}</p></div>
                            </div>
                            <div className="space-y-2">
                                {detail.payments.map(p => {
                                    const RV = REVIEW[p.review_status];
                                    return (
                                        <div key={p.id} className="rounded-lg border p-2.5 space-y-1.5" data-testid={`pago-${p.id}`}>
                                            <div className="flex items-center gap-2">
                                                <PaymentMethodLogo method={p.method} />
                                                <div className="min-w-0 flex-1">
                                                    <p className="text-sm font-medium">{paymentMethodLabel(p.method)} · <span className="font-mono">{formatCurrency(p.amount)}</span></p>
                                                    <p className="text-[11px] text-muted-foreground">
                                                        {new Date(p.created_at).toLocaleString('es-CO')}{p.reference ? ` · Ref. ${p.reference}` : ''}{p.created_by_name ? ` · Registró ${p.created_by_name}` : ''}
                                                    </p>
                                                </div>
                                                <span className={`text-xs flex items-center gap-1 ${RV.cls}`}><RV.icon className="w-3.5 h-3.5" />{RV.label}</span>
                                            </div>
                                            {p.review_note && <p className="text-[11px] text-red-300">Motivo: {p.review_note}</p>}
                                            {rejecting === p.id ? (
                                                <div className="space-y-1.5">
                                                    <Input value={note} onChange={(e) => setNote(e.target.value)} placeholder="¿Por qué se rechaza?" className="h-8 text-sm" autoFocus />
                                                    <div className="flex gap-2">
                                                        <Button size="sm" variant="ghost" onClick={() => { setRejecting(null); setNote(''); }}>Cancelar</Button>
                                                        <Button size="sm" className="bg-red-600 hover:bg-red-700" disabled={busy === p.id || note.trim().length < 3} onClick={() => review(p, 'rechazar', note.trim())}>Rechazar</Button>
                                                    </div>
                                                </div>
                                            ) : (
                                                <div className="flex flex-wrap gap-1.5">
                                                    {p.has_receipt && <Button size="sm" variant="outline" className="h-7" onClick={() => openReceipt(p)}><FileText className="w-3.5 h-3.5 mr-1" /> Comprobante</Button>}
                                                    {p.review_status !== 'confirmado' && (
                                                        <Button size="sm" className="h-7 bg-emerald-600 hover:bg-emerald-700" disabled={busy === p.id} onClick={() => review(p, 'confirmar')} data-testid={`confirmar-${p.id}`}>
                                                            {busy === p.id ? <Loader2 className="w-3.5 h-3.5 mr-1 animate-spin" /> : <CheckCircle2 className="w-3.5 h-3.5 mr-1" />} Confirmar
                                                        </Button>
                                                    )}
                                                    {p.review_status !== 'rechazado' && <Button size="sm" variant="outline" className="h-7 border-red-500/40 text-red-400" onClick={() => setRejecting(p.id)}><XCircle className="w-3.5 h-3.5 mr-1" /> Rechazar</Button>}
                                                    {p.review_status !== 'pendiente' && <Button size="sm" variant="ghost" className="h-7" disabled={busy === p.id} onClick={() => review(p, 'reabrir')}><Undo2 className="w-3.5 h-3.5 mr-1" /> Por confirmar</Button>}
                                                </div>
                                            )}
                                        </div>
                                    );
                                })}
                            </div>
                            {detail.payments.filter(p => p.review_status === 'pendiente').length > 1 && (
                                <Button className="w-full bg-emerald-600 hover:bg-emerald-700" disabled={busy === detail.order_id} onClick={() => confirmAll(detail)}>
                                    {busy === detail.order_id ? <Loader2 className="w-4 h-4 mr-2 animate-spin" /> : <CheckCheck className="w-4 h-4 mr-2" />} Confirmar todos los pagos de {detail.plate}
                                </Button>
                            )}
                        </>
                    )}
                </DialogContent>
            </Dialog>
        </div>
    );
};

export default Consolidacion;

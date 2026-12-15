import React, { useCallback, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { coordinatorQueuesAPI } from '../lib/api';
import { useAuth } from '../context/AuthContext';
import { Card, CardContent } from '../components/ui/card';
import { Button } from '../components/ui/button';
import {
    Calendar, Bot, UserPlus, Scissors, Wrench, Play, BadgeCheck, ShieldCheck, LogOut as LogOutIcon, CheckCircle2,
    RefreshCw, Clock, Star, ChevronRight, LayoutDashboard, QrCode } from 'lucide-react';

const CACHE_KEY = 'coord_summary_v1';
const readCache = () => { try { return JSON.parse(localStorage.getItem(CACHE_KEY) || 'null'); } catch { return null; } };
const writeCache = (d) => { try { localStorage.setItem(CACHE_KEY, JSON.stringify(d)); } catch { /* sin almacenamiento */ } };

const greet = () => { const h = new Date().getHours(); return h < 12 ? 'Buenos días' : h < 19 ? 'Buenas tardes' : 'Buenas noches'; };
const waitingFor = (iso) => {
    if (!iso) return '';
    const min = Math.max(0, Math.round((Date.now() - new Date(iso).getTime()) / 60000));
    return min < 60 ? `${min} min` : min < 1440 ? `${Math.floor(min / 60)} h ${min % 60} min` : `${Math.floor(min / 1440)} día(s)`;
};

// Pasos del flujo del coordinador con su conteo (mismo orden que el menú)
const STEPS = [
    { step: 1, to: '/appointments', label: 'Agendamiento', icon: Calendar, tone: 'text-sky-400',
        main: c => c.citas_hoy, sub: c => `Nueva Cita para cualquier cliente · ${c.clientes_bot} del bot por ingresar`, mainLabel: 'cita(s) hoy' },
    { step: 2, to: '/checkin', label: 'Check-in / Ingreso', icon: QrCode, tone: 'text-violet-400',
        main: c => c.por_ingresar_hoy, sub: () => 'Recibe el vehículo y haz su inspección', mainLabel: 'por llegar hoy' },
    { step: 3, to: '/auto-asignar', label: 'Autos por asignar', icon: UserPlus, tone: 'text-indigo-400', alert: c => c.por_asignar > 0,
        main: c => c.por_asignar, sub: c => `${c.en_corte} en corte · ${c.por_instalar} por instalar · ${c.en_instalacion} instalando`, mainLabel: 'sin técnico' },
    { step: 4, to: '/aprobacion-cortes', label: 'Aprobación de cortes', icon: ShieldCheck, tone: 'text-amber-400', alert: c => c.ppf_por_aprobar > 0,
        main: c => c.ppf_por_aprobar, sub: () => 'Cortes de PPF esperando tu aprobación', mainLabel: 'por aprobar' },
    { step: 5, to: '/priorizar', label: 'Priorizar', icon: Star, tone: 'text-yellow-400',
        main: c => c.por_instalar + c.en_corte, sub: () => 'Vehículos en la cola de los técnicos', mainLabel: 'en cola' },
    { step: 6, to: '/service-orders', label: 'Actualizar órdenes', icon: Wrench, tone: 'text-cyan-400',
        main: c => c.en_calidad, sub: () => 'En control de calidad', mainLabel: 'en calidad' },
    { step: 7, to: '/autos-salida', label: 'Listos para entrega', icon: LogOutIcon, tone: 'text-emerald-400',
        main: c => c.listos_entrega, sub: c => `${c.entregados_hoy} entregado(s) hoy`, mainLabel: 'por entregar' },
];

const Skeleton = () => <div className="h-7 w-14 rounded bg-muted animate-pulse" />;

/** Inicio del coordinador: carga rápida con el resumen de cada paso del flujo (muestra lo último guardado mientras actualiza) */
export const CoordinadorInicio = () => {
    const { user } = useAuth();
    const [data, setData] = useState(readCache);
    const [loading, setLoading] = useState(false);

    const load = useCallback(async () => {
        setLoading(true);
        try {
            const { data: d } = await coordinatorQueuesAPI.summary();
            setData(d);
            writeCache(d);
        } catch {
            /* si falla se queda lo último guardado; el aviso de conexión explica el motivo */
        } finally {
            setLoading(false);
        }
    }, []);
    useEffect(() => {
        load();
        const t = setInterval(() => document.visibilityState === 'visible' && load(), 60000);
        return () => clearInterval(t);
    }, [load]);

    const c = data?.counts;
    const updated = data?.updated_at ? new Date(data.updated_at).toLocaleTimeString('es-CO', { hour: 'numeric', minute: '2-digit' }) : null;

    return (
        <div className="space-y-5" data-testid="coordinador-inicio">
            <div className="flex items-start justify-between gap-3 flex-wrap">
                <div>
                    <h1 className="font-heading text-3xl md:text-4xl flex items-center gap-2">
                        <LayoutDashboard className="w-8 h-8 text-primary" /> {greet()}, {(user?.name || '').split(' ')[0]}
                    </h1>
                    <p className="text-muted-foreground">Así va el taller hoy. Toca un paso para ir a trabajarlo.</p>
                </div>
                <Button variant="outline" onClick={load} disabled={loading}>
                    <RefreshCw className={`w-4 h-4 mr-2 ${loading ? 'animate-spin' : ''}`} />
                    {updated ? `Actualizado ${updated}` : 'Actualizar'}
                </Button>
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-3 gap-3" data-testid="coordinador-pasos">
                {STEPS.map(s => {
                    const Icon = s.icon;
                    const hot = c && s.alert?.(c);
                    return (
                        <Link key={s.step} to={s.to} data-testid={`paso-${s.step}`}
                            className={`group rounded-xl border p-4 bg-card hover:border-primary/60 transition-colors ${hot ? 'border-amber-500/50 bg-amber-500/5' : ''}`}>
                            <div className="flex items-center gap-2">
                                <span className="w-6 h-6 rounded-full border-2 border-primary/50 text-primary text-xs font-bold flex items-center justify-center">{s.step}</span>
                                <Icon className={`w-4 h-4 ${s.tone}`} />
                                <span className="font-medium text-sm">{s.label}</span>
                                <ChevronRight className="w-4 h-4 ml-auto text-muted-foreground group-hover:text-primary" />
                            </div>
                            <div className="mt-3 flex items-baseline gap-2">
                                {c ? <span className={`font-mono text-3xl font-bold ${hot ? 'text-amber-400' : ''}`}>{s.main(c)}</span> : <Skeleton />}
                                <span className="text-xs text-muted-foreground">{s.mainLabel}</span>
                            </div>
                            <p className="text-xs text-muted-foreground mt-1">{c ? s.sub(c) : ' '}</p>
                        </Link>
                    );
                })}
            </div>

            <div className="grid grid-cols-1 lg:grid-cols-2 gap-3">
                <Card><CardContent className="p-4 space-y-2" data-testid="coordinador-esperando">
                    <p className="text-sm font-semibold flex items-center gap-2"><Clock className="w-4 h-4 text-indigo-400" /> Llevan más tiempo esperando técnico</p>
                    {!data ? <div className="space-y-2">{[1, 2, 3].map(i => <div key={i} className="h-5 rounded bg-muted animate-pulse" />)}</div>
                        : data.waiting.length === 0 ? <p className="text-sm text-emerald-400 flex items-center gap-1"><CheckCircle2 className="w-4 h-4" /> Todos los vehículos tienen técnico.</p>
                            : data.waiting.map(o => (
                                <Link key={o.id} to="/auto-asignar" className="flex items-center justify-between gap-2 text-sm rounded px-2 py-1.5 hover:bg-muted/50">
                                    <span className="flex items-center gap-2 min-w-0">
                                        <span className="font-mono font-semibold">{o.plate}</span>
                                        <span className="text-muted-foreground truncate">{[o.brand, o.model].filter(Boolean).join(' ')}</span>
                                        {o.is_priority && <Star className="w-3.5 h-3.5 text-amber-400 shrink-0" />}
                                    </span>
                                    <span className="text-xs text-amber-300 shrink-0">{waitingFor(o.ingreso_at)}</span>
                                </Link>
                            ))}
                </CardContent></Card>
                <Card><CardContent className="p-4 space-y-2">
                    <p className="text-sm font-semibold flex items-center gap-2"><Play className="w-4 h-4 text-yellow-400" /> El taller ahora</p>
                    {[['Clientes del bot por ingresar', c?.clientes_bot, Bot, '/appointments'],
                        ['En corte', c?.en_corte, Scissors, '/auto-asignar'],
                        ['Instalando', c?.en_instalacion, Play, '/auto-asignar'],
                        ['En control de calidad', c?.en_calidad, BadgeCheck, '/service-orders'],
                        ['Entregados hoy', c?.entregados_hoy, CheckCircle2, '/autos-salida']].map(([l, v, Icon, to]) => (
                        <Link key={l} to={to} className="flex items-center justify-between text-sm rounded px-2 py-1.5 hover:bg-muted/50">
                            <span className="flex items-center gap-2 text-muted-foreground"><Icon className="w-4 h-4" /> {l}</span>
                            {c ? <span className="font-mono font-semibold">{v}</span> : <div className="h-4 w-8 rounded bg-muted animate-pulse" />}
                        </Link>
                    ))}
                </CardContent></Card>
            </div>
        </div>
    );
};

export default CoordinadorInicio;

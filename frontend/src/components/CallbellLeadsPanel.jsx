import React, { useCallback, useEffect, useState } from 'react';
import { callbellAPI } from '../lib/api';
import { Card, CardContent } from './ui/card';
import { Button } from './ui/button';
import { formatDateTime, formatCurrency, ORDER_STATUS_LABELS } from '../lib/utils';
import { useAuth } from '../context/AuthContext';
import { toast } from 'sonner';
import { Bot, RefreshCw, CalendarPlus, X, ExternalLink, AlertTriangle, Loader2, CheckCircle2, Headset, Copy } from 'lucide-react';

const PAY_LABELS = {
    efectivo: 'Efectivo', breb: 'Bre-B', nequi: 'Nequi', daviplata: 'Daviplata', davivienda: 'Davivienda', bancolombia: 'Bancolombia',
    tarjeta_debito: 'Tarjeta débito', tarjeta_credito: 'Tarjeta crédito', transferencia: 'Transferencia', tarjeta: 'Tarjeta',
};
export const payLabel = (code) => PAY_LABELS[code] || code;

/** Texto con los datos del cliente, en el mismo formato del formulario del chat: se pega en Nueva Cita → "Pegar datos del cliente". */
export const leadClientText = (l) => {
    const f = l.fields || {};
    const rows = [
        ['Nombre completo', f.nombre || l.name],
        ['Vehículo', [f.marca, f.modelo].filter(Boolean).join(' ')],
        ['Placa', f.placa],
        ['Celular', (f.telefono || l.phone || '').replace(/[^\d]/g, '').replace(/^57(?=\d{10}$)/, '')],
        ['Correo electrónico', f.email],
        ['Cédula', f.cedula],
        ['Servicio o calidad elegida', f.servicio_nombre || f.servicio],
        ['Valor pactado', f.valor ? formatCurrency(f.valor) : ''],
        ['Método de pago', f.pago ? payLabel(f.pago) : ''],
    ];
    return rows.filter(([, v]) => v).map(([k, v]) => `${k}: ${v}`).join('\n');
};

export const copyText = async (text) => {
    try {
        await navigator.clipboard.writeText(text);
    } catch {
        // Navegadores sin permiso de portapapeles: se copia con un campo temporal
        const ta = document.createElement('textarea');
        ta.value = text; ta.style.position = 'fixed'; ta.style.opacity = '0';
        document.body.appendChild(ta); ta.select(); document.execCommand('copy'); ta.remove();
    }
};

/**
 * Agendamiento: leads de Callbell por ingresar (contactos del equipo con la etiqueta de agendado), con los datos
 * que el cliente escribió en el chat. El asesor o el coordinador los agenda. Props: onSchedule(lead), refreshKey
 */
/** Quién atendió el chat y a quién está asignado el contacto en Callbell */
const AgentLine = ({ l }) => {
    if (!l.attended_by_name && !l.assigned_name) return null;
    const same = l.attended_by_name && l.attended_by_name === l.assigned_name;
    return (
        <p className="text-xs text-sky-300 flex items-center gap-1 flex-wrap" data-testid={`callbell-agent-${l.uuid}`}>
            <Headset className="w-3 h-3" />
            {same ? <>Atendió y asignado: <b>{l.attended_by_name}</b></> : <>
                {l.attended_by_name && <>Atendió en el chat: <b>{l.attended_by_name}</b></>}
                {l.attended_by_name && l.assigned_name && <span className="text-muted-foreground">·</span>}
                {l.assigned_name && <>Asignado en Callbell: <b>{l.assigned_name}</b></>}
            </>}
        </p>
    );
};

export const CallbellLeadsPanel = ({ onSchedule, refreshKey, onSynced }) => {
    const [leads, setLeads] = useState([]);
    const [scheduled, setScheduled] = useState([]);
    const [tab, setTab] = useState('pendiente');
    const [syncing, setSyncing] = useState(false);
    const [link, setLink] = useState(null); // { linked, since }
    const { user } = useAuth();
    const isAdvisor = user?.role === 'asesor';

    const load = useCallback(() => {
        callbellAPI.leads('pendiente').then(res => setLeads(res.data || [])).catch(() => setLeads([]));
        callbellAPI.leads('agendado').then(res => setScheduled(res.data || [])).catch(() => setScheduled([]));
        callbellAPI.me().then(res => setLink(res.data)).catch(() => {});
    }, []);

    useEffect(() => { load(); }, [load, refreshKey]);

    const sync = async () => {
        setSyncing(true);
        try {
            const { data } = await callbellAPI.sync();
            toast.success(data.message || 'Sincronizando con Callbell');
            // La sincronización corre en el servidor: se recargan los leads mientras termina
            [15000, 45000, 90000].forEach(ms => setTimeout(() => { load(); onSynced?.(); }, ms));
        } catch (e) {
            toast.error(e.response?.data?.detail || 'No se pudo sincronizar con Callbell');
        } finally {
            setSyncing(false);
        }
    };

    const discard = async (lead) => {
        await callbellAPI.discard(lead.uuid).catch(() => {});
        toast.success('Lead descartado');
        load();
    };

    return (
        <Card className="border-emerald-500/30" data-testid="callbell-leads">
            <CardContent className="pt-5 space-y-3">
                <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2">
                    <div>
                        <p className="font-heading text-lg flex items-center gap-2"><Bot className="w-5 h-5 text-emerald-400" /> Clientes Bot</p>
                        <p className="text-xs text-muted-foreground">
                            Clientes del equipo de Callbell con el formulario de agendamiento diligenciado en el chat{link?.since ? `, desde el ${new Date(`${link.since}T12:00:00`).toLocaleDateString('es-CO', { day: 'numeric', month: 'long' })}` : ''}. Revisa y toca Agendar para crear la cita.
                        </p>
                    </div>
                    <Button size="sm" variant="outline" onClick={sync} disabled={syncing} data-testid="callbell-sync">
                        {syncing ? <Loader2 className="w-4 h-4 mr-1 animate-spin" /> : <RefreshCw className="w-4 h-4 mr-1" />} Sincronizar
                    </Button>
                </div>
                <div className="flex gap-1 border-b">
                    {[['pendiente', `Por ingresar (${leads.length})`], ['agendado', `${isAdvisor ? 'Mis citas agendadas' : 'Agendados'} (${scheduled.length})`]].map(([k, label]) => (
                        <button key={k} type="button" onClick={() => setTab(k)} data-testid={`callbell-tab-${k}`}
                            className={`px-3 py-1.5 text-sm -mb-px border-b-2 ${tab === k ? 'border-emerald-400 text-emerald-300' : 'border-transparent text-muted-foreground'}`}>
                            {label}
                        </button>
                    ))}
                </div>
                {tab === 'agendado' ? (
                    scheduled.length === 0 ? <p className="text-sm text-muted-foreground">Aún no hay citas del bot{isAdvisor ? ' a tu nombre' : ''}.</p> : (
                        <div className="space-y-2 max-h-96 overflow-y-auto">
                            {scheduled.map(l => (
                                <div key={l.uuid} className="rounded-md border p-2.5 flex items-center justify-between gap-2 text-sm" data-testid={`callbell-done-${l.uuid}`}>
                                    <div className="min-w-0">
                                        <p className="font-medium truncate">{l.name || l.phone} <span className="text-muted-foreground font-normal">· {l.order_plate || l.fields?.placa}</span></p>
                                        <p className="text-xs text-muted-foreground">
                                            {l.order_date} {l.order_time} · Orden {l.order_code}
                                            {!isAdvisor && <> · <span className="text-purple-400">{l.advisor_name || 'Sin asesor'}</span></>}
                                        </p>
                                        <AgentLine l={l} />
                                    </div>
                                    <span className="text-xs px-2 py-0.5 rounded bg-muted shrink-0">{ORDER_STATUS_LABELS[l.order_status] || l.order_status || '—'}</span>
                                </div>
                            ))}
                        </div>
                    )
                ) : leads.length === 0 ? (
                    isAdvisor && link && !link.linked ? (
                        <p className="text-sm text-amber-300 rounded-md border border-amber-500/40 bg-amber-500/5 p-3" data-testid="callbell-not-linked">
                            Tu cuenta todavía no está vinculada con tu usuario de Callbell, por eso no te llegan tus clientes.
                            Pídele al administrador que la vincule en Configuración → Callbell → Asesores de Callbell (botón Vincular).
                        </p>
                    ) : (
                        <p className="text-sm text-muted-foreground">No tienes clientes del bot por ingresar. Cuando el bot te asigne uno con el formulario lleno, aparece aquí.</p>
                    )
                ) : leads.map(l => (
                    <div key={l.uuid} className="rounded-md border p-3 flex flex-col sm:flex-row sm:items-center justify-between gap-2" data-testid={`callbell-lead-${l.uuid}`}>
                        <div className="min-w-0 text-sm">
                            <p className="font-medium">{l.name || 'Sin nombre'} <span className="text-muted-foreground font-normal">· {l.phone}</span></p>
                            <p className="text-xs text-muted-foreground break-words">
                                {[l.fields?.placa, [l.fields?.marca, l.fields?.modelo].filter(Boolean).join(' '), l.fields?.servicio_nombre || l.fields?.servicio,
                                    l.fields?.valor && formatCurrency(l.fields.valor), l.fields?.pago && `Pago: ${payLabel(l.fields.pago)}`,
                                    l.fields?.email, l.fields?.fecha && `Fecha: ${l.fields.fecha}`, l.fields?.hora && `Hora: ${l.fields.hora}`].filter(Boolean).join(' · ') || 'Sin datos en el chat'}
                            </p>
                            {l.problem
                                ? <p className="text-xs text-amber-400 flex items-center gap-1 mt-0.5"><AlertTriangle className="w-3 h-3" /> {l.problem}</p>
                                : <p className="text-xs text-emerald-400 flex items-center gap-1 mt-0.5"><CheckCircle2 className="w-3 h-3" /> Listo para agendar</p>}
                            <AgentLine l={l} />
                            {l.team_name && <p className="text-[11px] text-muted-foreground">Equipo: {l.team_name}</p>}
                            <p className="text-xs text-purple-400">{l.advisor_name ? `Asesor en la app: ${l.advisor_name}`
                                : l.assigned_name ? 'Lo ven todos los asesores: queda de quien lo agende'
                                : 'Sin asesor en Callbell: lo toma quien lo agende'}</p>
                            <p className="text-[11px] text-muted-foreground">{formatDateTime(l.updated_at)}</p>
                        </div>
                        <div className="flex gap-1.5 shrink-0">
                            {l.conversation_href && (
                                <Button size="sm" variant="ghost" asChild>
                                    <a href={l.conversation_href} target="_blank" rel="noreferrer" title="Abrir chat en Callbell"><ExternalLink className="w-4 h-4" /></a>
                                </Button>
                            )}
                            <Button size="sm" variant="outline" title="Copiar datos del cliente" data-testid={`callbell-copy-${l.uuid}`}
                                onClick={async () => { await copyText(leadClientText(l)); toast.success('Datos del cliente copiados', { description: 'Pégalos en Nueva Cita → "Pegar datos del cliente".' }); }}>
                                <Copy className="w-4 h-4 sm:mr-1" /><span className="hidden sm:inline">Copiar datos del cliente</span>
                            </Button>
                            <Button size="sm" variant="ghost" onClick={() => discard(l)} title="Descartar"><X className="w-4 h-4" /></Button>
                            <Button size="sm" onClick={() => onSchedule?.(l)} data-testid={`callbell-schedule-${l.uuid}`}>
                                <CalendarPlus className="w-4 h-4 mr-1" /> Agendar
                            </Button>
                        </div>
                    </div>
                ))}
            </CardContent>
        </Card>
    );
};

export default CallbellLeadsPanel;

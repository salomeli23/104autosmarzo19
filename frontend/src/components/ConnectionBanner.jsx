import React, { useCallback, useEffect, useRef, useState } from 'react';
import { WifiOff, SignalLow, Wifi, X } from 'lucide-react';

const PING_URL = `${process.env.REACT_APP_BACKEND_URL || ''}/api/`;
const PING_EVERY_MS = 30000;   // revisión periódica mientras la app está visible
const SLOW_MS = 2500;          // respuesta más lenta que esto = señal débil
const TIMEOUT_MS = 8000;       // sin respuesta en este tiempo = señal débil (o sin servicio)

/** Señal débil según el navegador (Chrome / Android; Safari no lo informa) */
const browserSaysWeak = () => {
    const c = navigator.connection || navigator.mozConnection || navigator.webkitConnection;
    if (!c) return false;
    return ['slow-2g', '2g'].includes(c.effectiveType) || (c.downlink > 0 && c.downlink < 0.4) || c.rtt > 1500;
};

/**
 * Aviso arriba de la pantalla: sin internet (rojo), señal débil (ámbar) y "conexión restablecida" (verde, unos segundos).
 * Mide la señal con el navegador y con una consulta liviana al servidor cada 30 segundos.
 */
export const ConnectionBanner = () => {
    const [online, setOnline] = useState(() => navigator.onLine !== false);
    const [weak, setWeak] = useState(false);
    const [restored, setRestored] = useState(false);
    const [dismissedWeak, setDismissedWeak] = useState(false);
    const wasOffline = useRef(false);

    const check = useCallback(async () => {
        if (navigator.onLine === false) { setOnline(false); return; }
        if (document.visibilityState === 'hidden') return;
        const ctrl = new AbortController();
        const timer = setTimeout(() => ctrl.abort(), TIMEOUT_MS);
        const started = performance.now();
        try {
            await fetch(PING_URL, { method: 'GET', cache: 'no-store', signal: ctrl.signal });
            const ms = performance.now() - started;
            setOnline(true);
            setWeak(ms > SLOW_MS || browserSaysWeak());
        } catch {
            // Sin respuesta: si el navegador dice que hay red, es señal muy débil
            setWeak(true);
        } finally {
            clearTimeout(timer);
        }
    }, []);

    useEffect(() => {
        const goOnline = () => { setOnline(true); check(); };
        const goOffline = () => setOnline(false);
        const c = navigator.connection || navigator.mozConnection || navigator.webkitConnection;
        const onChange = () => check();
        window.addEventListener('online', goOnline);
        window.addEventListener('offline', goOffline);
        document.addEventListener('visibilitychange', onChange);
        c?.addEventListener?.('change', onChange);
        check();
        const t = setInterval(check, PING_EVERY_MS);
        return () => {
            window.removeEventListener('online', goOnline);
            window.removeEventListener('offline', goOffline);
            document.removeEventListener('visibilitychange', onChange);
            c?.removeEventListener?.('change', onChange);
            clearInterval(t);
        };
    }, [check]);

    // Al volver la conexión: aviso verde por 4 segundos
    useEffect(() => {
        if (!online) { wasOffline.current = true; setRestored(false); return undefined; }
        if (!wasOffline.current) return undefined;
        wasOffline.current = false;
        setRestored(true);
        const t = setTimeout(() => setRestored(false), 4000);
        return () => clearTimeout(t);
    }, [online]);

    // Si la señal mejora, el aviso de señal débil puede volver a salir la próxima vez
    useEffect(() => { if (!weak) setDismissedWeak(false); }, [weak]);

    let banner = null;
    if (!online) {
        banner = { cls: 'bg-red-600 text-white', Icon: WifiOff, text: 'Sin conexión a internet. Revisa tu wifi o tus datos: lo que hagas no se guardará hasta que vuelva la señal.' };
    } else if (restored) {
        banner = { cls: 'bg-emerald-600 text-white', Icon: Wifi, text: 'Conexión restablecida.' };
    } else if (weak && !dismissedWeak) {
        banner = { cls: 'bg-amber-500 text-black', Icon: SignalLow, text: 'Señal débil: la app puede ir lenta. Para una mejor experiencia, acércate al wifi o busca mejor cobertura.', dismiss: true };
    }
    if (!banner) return null;
    const { cls, Icon, text, dismiss } = banner;
    return (
        <div role="status" aria-live="polite" data-testid="connection-banner"
            className={`fixed top-0 inset-x-0 z-[100] pt-[env(safe-area-inset-top)] shadow-lg ${cls}`}>
            <div className="flex items-center gap-2 px-3 py-2 text-sm font-medium max-w-5xl mx-auto">
                <Icon className="w-4 h-4 shrink-0" />
                <span className="flex-1">{text}</span>
                {dismiss && (
                    <button type="button" onClick={() => setDismissedWeak(true)} aria-label="Cerrar aviso" className="p-1 rounded hover:bg-black/10">
                        <X className="w-4 h-4" />
                    </button>
                )}
            </div>
        </div>
    );
};

export default ConnectionBanner;

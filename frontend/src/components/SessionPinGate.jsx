import React, { useCallback, useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useAuth } from '../context/AuthContext';
import { authAPI } from '../lib/api';
import { ForcePasswordChange } from './ForcePasswordChange';
import { Button } from './ui/button';
import { toast } from 'sonner';
import { Delete, Loader2, LockKeyhole, LogOut, ShieldCheck } from 'lucide-react';

const PIN_LENGTH = 5;
const LOGO_URL = "https://customer-assets-v7afamib.emergentagent.net/job_b82a71c1-21ff-43aa-b9e3-58e664ba5004/artifacts/bi9tgemi_Recurso%203%402x.png";
const KEYS = ['1', '2', '3', '4', '5', '6', '7', '8', '9', '', '0', 'del'];

/** Puntos del PIN y teclado en pantalla (también funciona con el teclado físico) */
const PinPad = ({ value, onChange, onComplete, busy }) => {
    const press = useCallback((k) => {
        if (busy) return;
        if (k === 'del') { onChange(value.slice(0, -1)); return; }
        if (!/^\d$/.test(k) || value.length >= PIN_LENGTH) return;
        const next = value + k;
        onChange(next);
        if (next.length === PIN_LENGTH) onComplete(next);
    }, [busy, value, onChange, onComplete]);

    useEffect(() => {
        const onKey = (e) => {
            if (/^\d$/.test(e.key)) press(e.key);
            else if (e.key === 'Backspace') press('del');
        };
        window.addEventListener('keydown', onKey);
        return () => window.removeEventListener('keydown', onKey);
    }, [press]);

    return (
        <div className="space-y-5">
            <div className="flex justify-center gap-3" aria-label="PIN">
                {Array.from({ length: PIN_LENGTH }).map((_, i) => (
                    <span key={i} className={`w-4 h-4 rounded-full border-2 ${i < value.length ? 'bg-primary border-primary' : 'border-muted-foreground/50'}`} />
                ))}
            </div>
            <div className="grid grid-cols-3 gap-2 max-w-xs mx-auto">
                {KEYS.map((k, i) => (k === '' ? <span key={i} /> : (
                    <button key={i} type="button" disabled={busy} onClick={() => press(k)} data-testid={`session-pin-key-${k}`}
                        aria-label={k === 'del' ? 'Borrar' : k}
                        className="h-14 rounded-xl border text-xl font-semibold hover:bg-muted/60 active:bg-primary/20 disabled:opacity-50 flex items-center justify-center">
                        {k === 'del' ? <Delete className="w-5 h-5" /> : k}
                    </button>
                )))}
            </div>
        </div>
    );
};

/**
 * Después de entrar, toda sesión confirma el PIN personal de 5 dígitos.
 * Si el usuario no tiene PIN (o tiene uno de 4 dígitos), primero lo crea; ese PIN también sirve para aprobar dentro de la app.
 */
export const SessionPinGate = () => {
    const { user, unlock, logout } = useAuth();
    const navigate = useNavigate();
    const setup = !!user?.pin_setup_required;
    const [step, setStep] = useState('first'); // first | confirm (solo al crear)
    const [pin, setPin] = useState('');
    const [first, setFirst] = useState('');
    const [busy, setBusy] = useState(false);

    const leave = () => { logout(); navigate('/login'); };
    const restart = () => { setPin(''); setFirst(''); setStep('first'); };

    const complete = useCallback(async (value) => {
        if (setup && step === 'first') {
            setFirst(value);
            setPin('');
            setStep('confirm');
            return;
        }
        if (setup && value !== first) {
            toast.error('Los dos PIN no coinciden. Escríbelo de nuevo');
            restart();
            return;
        }
        setBusy(true);
        try {
            const { data } = setup ? await authAPI.changePin({ new_pin: value }) : await authAPI.sessionPin(value);
            if (setup) toast.success(data.message);
            unlock(data.access_token, data.user);
        } catch (e) {
            toast.error(e.response?.data?.detail || 'No se pudo confirmar el PIN');
            restart();
        } finally {
            setBusy(false);
        }
    }, [setup, step, first, unlock]);

    // Cuenta con contraseña temporal: primero la cambia
    if (user?.must_change_password) return <div className="min-h-screen bg-background"><ForcePasswordChange /></div>;

    const title = setup ? (step === 'first' ? 'Crea tu PIN de 5 dígitos' : 'Repite tu PIN') : 'Escribe tu PIN';
    const hint = setup
        ? 'Lo pedirá la app cada vez que entres y para aprobar procesos (citas, pagos, órdenes). No uses números repetidos ni consecutivos.'
        : 'Para tu seguridad, confirma tu PIN personal para entrar.';
    return (
        <div className="min-h-screen bg-background flex items-center justify-center p-4" data-testid="session-pin-gate">
            <div className="w-full max-w-sm rounded-2xl border bg-card p-6 space-y-5 shadow-xl">
                <div className="text-center space-y-2">
                    <img src={LOGO_URL} alt="Polarizados Manager" className="h-12 w-auto mx-auto object-contain" />
                    <p className="font-heading text-2xl flex items-center justify-center gap-2" data-testid="session-pin-title">
                        {setup ? <ShieldCheck className="w-6 h-6 text-primary" /> : <LockKeyhole className="w-6 h-6 text-primary" />} {title}
                    </p>
                    <p className="text-sm">Hola, <b>{user?.name}</b></p>
                    <p className="text-xs text-muted-foreground">{hint}</p>
                </div>
                <PinPad value={pin} onChange={setPin} onComplete={complete} busy={busy} />
                {busy && <p className="text-center text-sm text-muted-foreground flex items-center justify-center gap-2"><Loader2 className="w-4 h-4 animate-spin" /> Verificando…</p>}
                <div className="flex justify-between items-center">
                    {setup && step === 'confirm'
                        ? <Button variant="ghost" size="sm" onClick={restart} disabled={busy}>Empezar de nuevo</Button>
                        : <span />}
                    <Button variant="ghost" size="sm" onClick={leave} disabled={busy} data-testid="session-pin-logout"><LogOut className="w-4 h-4 mr-1" /> Salir</Button>
                </div>
            </div>
        </div>
    );
};

export default SessionPinGate;

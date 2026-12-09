import React, { useState } from 'react';
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogDescription } from './ui/dialog';
import { Button } from './ui/button';
import { Input } from './ui/input';
import { Label } from './ui/label';
import { authAPI } from '../lib/api';
import { toast } from 'sonner';
import { LockKeyhole, Loader2, Eye, EyeOff } from 'lucide-react';

/** El usuario cambia su propia contraseña (pide la actual). */
export const ChangePasswordDialog = ({ open, onOpenChange }) => {
    const [current, setCurrent] = useState('');
    const [next, setNext] = useState('');
    const [confirm, setConfirm] = useState('');
    const [show, setShow] = useState(false);
    const [busy, setBusy] = useState(false);

    const reset = () => { setCurrent(''); setNext(''); setConfirm(''); setShow(false); };
    const close = (v) => { if (busy) return; if (!v) reset(); onOpenChange(v); };

    const submit = async (e) => {
        e?.preventDefault();
        if (next.length < 8) { toast.error('La contraseña nueva debe tener al menos 8 caracteres'); return; }
        if (next !== confirm) { toast.error('La contraseña nueva y la confirmación no coinciden'); return; }
        setBusy(true);
        try {
            const { data } = await authAPI.changePassword({ current_password: current, new_password: next });
            toast.success(`${data.message}. Úsala la próxima vez que entres`);
            reset();
            onOpenChange(false);
        } catch (err) {
            toast.error(err.response?.data?.detail || 'No se pudo cambiar la contraseña');
        } finally {
            setBusy(false);
        }
    };

    const type = show ? 'text' : 'password';
    return (
        <Dialog open={open} onOpenChange={close}>
            <DialogContent className="max-w-sm" data-testid="change-password-dialog">
                <DialogHeader>
                    <DialogTitle className="flex items-center gap-2"><LockKeyhole className="w-5 h-5 text-primary" /> Cambiar contraseña</DialogTitle>
                    <DialogDescription>Escribe la contraseña con la que entras hoy y la nueva.</DialogDescription>
                </DialogHeader>
                <form onSubmit={submit} className="space-y-3">
                    <div className="space-y-1">
                        <Label>Contraseña actual</Label>
                        <div className="flex gap-2">
                            <Input type={type} autoComplete="current-password" value={current} onChange={(e) => setCurrent(e.target.value)} autoFocus data-testid="change-pw-current" />
                            <Button type="button" variant="ghost" size="icon" onClick={() => setShow(v => !v)} aria-label="Mostrar contraseñas">
                                {show ? <EyeOff className="w-4 h-4" /> : <Eye className="w-4 h-4" />}
                            </Button>
                        </div>
                    </div>
                    <div className="space-y-1">
                        <Label>Contraseña nueva (mínimo 8 caracteres)</Label>
                        <Input type={type} autoComplete="new-password" value={next} onChange={(e) => setNext(e.target.value)} data-testid="change-pw-new" />
                    </div>
                    <div className="space-y-1">
                        <Label>Repite la contraseña nueva</Label>
                        <Input type={type} autoComplete="new-password" value={confirm} onChange={(e) => setConfirm(e.target.value)} data-testid="change-pw-confirm" />
                    </div>
                    <div className="flex gap-2 pt-1">
                        <Button type="button" variant="ghost" onClick={() => close(false)} disabled={busy}>Cancelar</Button>
                        <Button type="submit" className="flex-1" disabled={busy || !current || next.length < 8 || !confirm} data-testid="change-pw-save">
                            {busy ? <Loader2 className="w-4 h-4 mr-1 animate-spin" /> : <LockKeyhole className="w-4 h-4 mr-1" />} Guardar
                        </Button>
                    </div>
                </form>
            </DialogContent>
        </Dialog>
    );
};

export default ChangePasswordDialog;

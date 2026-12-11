import React, { useEffect, useState } from 'react';
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogDescription } from './ui/dialog';
import { Button } from './ui/button';
import { Input } from './ui/input';
import { Loader2, Lock, CheckCircle2 } from 'lucide-react';

/**
 * Pide el PIN para confirmar pagos.
 * open: texto de lo que se confirma (o null para cerrar) · onSubmit(pin) devuelve una promesa · onClose()
 */
export const ConfirmPinDialog = ({ open, onSubmit, onClose }) => {
    const [pin, setPin] = useState('');
    const [busy, setBusy] = useState(false);
    useEffect(() => { if (open) setPin(''); }, [open]);

    const submit = async (e) => {
        e?.preventDefault();
        if (pin.length < 4) return;
        setBusy(true);
        try {
            await onSubmit(pin);
        } catch {
            setPin('');
        } finally {
            setBusy(false);
        }
    };

    return (
        <Dialog open={!!open} onOpenChange={(v) => !v && !busy && onClose()}>
            <DialogContent className="max-w-xs" data-testid="confirm-pin-dialog">
                <DialogHeader>
                    <DialogTitle className="flex items-center gap-2"><Lock className="w-5 h-5 text-emerald-400" /> Tu PIN para confirmar</DialogTitle>
                    <DialogDescription>{open}</DialogDescription>
                </DialogHeader>
                <form onSubmit={submit} className="space-y-3">
                    <Input type="password" inputMode="numeric" autoComplete="off" autoFocus maxLength={10} value={pin}
                        onChange={(e) => setPin(e.target.value.replace(/\D/g, '').slice(0, 10))} placeholder="••••"
                        className="font-mono text-xl tracking-[0.5em] text-center h-12" data-testid="confirm-pin-input" />
                    <Button type="submit" className="w-full bg-emerald-600 hover:bg-emerald-700" disabled={busy || pin.length < 4} data-testid="confirm-pin-submit">
                        {busy ? <Loader2 className="w-4 h-4 mr-2 animate-spin" /> : <CheckCircle2 className="w-4 h-4 mr-2" />} Confirmar
                    </Button>
                </form>
            </DialogContent>
        </Dialog>
    );
};

export default ConfirmPinDialog;

import React, { useState, useEffect } from 'react';
import { useAuth } from '../context/AuthContext';
import { usersAPI, settingsAPI, authAPI } from '../lib/api';
import { Card, CardContent, CardHeader, CardTitle } from '../components/ui/card';
import { Button } from '../components/ui/button';
import { Input } from '../components/ui/input';
import { Label } from '../components/ui/label';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '../components/ui/select';
import { ROLE_LABELS } from '../lib/utils';
import { BulkTechniciansCard } from '../components/BulkTechniciansCard';
import { CoordinatorPinCard } from '../components/CoordinatorPinCard';
import { AccessShareCard } from '../components/AccessShareCard';
import { DeleteUserButton, DeleteUserPinCard } from '../components/DeleteUser';
import { CallbellSettingsCard } from '../components/CallbellSettingsCard';
import { toast } from 'sonner';
import { Settings as SettingsIcon, Users, Shield, User, KeyRound, Eye, EyeOff, UserPlus, LockKeyhole, Hash, Pencil } from 'lucide-react';
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogDescription, DialogFooter } from '../components/ui/dialog';
import { DiscountCodesSection } from '../components/DiscountCodesSection';
import { SedesSection, CarSeriesSection, ServiceExtrasSection, TechnicianRolesSection } from '../components/SettingsSections';


// ID de entrada aleatorio de 10 dígitos (sin empezar en 0)
const randomEntryId = () => {
    const n = new Uint32Array(10);
    window.crypto.getRandomValues(n);
    return Array.from(n, (v, i) => (i === 0 ? 1 + (v % 9) : v % 10)).join('');
};

export const Settings = () => {
    const { user } = useAuth();
    const [users, setUsers] = useState([]);
    const [loading, setLoading] = useState(true);

    // Booking PIN
    const [bookingPin, setBookingPin] = useState('');
    const [newPin, setNewPin] = useState('');
    const [confirmPin, setConfirmPin] = useState('');
    const [showPin, setShowPin] = useState(false);
    const [pinLoading, setPinLoading] = useState(false);
    const [pinSaving, setPinSaving] = useState(false);

    // Completion PIN
    const [completionPin, setCompletionPin] = useState('');
    const [newCompletionPin, setNewCompletionPin] = useState('');
    const [confirmCompletionPin, setConfirmCompletionPin] = useState('');
    const [showCompletionPin, setShowCompletionPin] = useState(false);
    const [completionPinLoading, setCompletionPinLoading] = useState(false);
    const [completionPinSaving, setCompletionPinSaving] = useState(false);

    // Crear usuario
    const emptyNewUser = { name: '', username: '', email: '', phone: '', role: 'accesorios', password: '', pin: '', entry_id: '' };
    const [newUser, setNewUser] = useState(emptyNewUser);
    const [creatingUser, setCreatingUser] = useState(false);
    const [createdAccess, setCreatedAccess] = useState(null); // acceso del usuario recién creado, para copiar o enviar

    // Restablecer contraseña (admin)
    const [resetUser, setResetUser] = useState(null);
    const [editUser, setEditUser] = useState(null); // { id, name, username, email }
    const [savingEdit, setSavingEdit] = useState(false);
    const [pinUser, setPinUser] = useState(null);
    const [pinValue, setPinValue] = useState('');
    const [entryValue, setEntryValue] = useState('');
    const [savingPin, setSavingPin] = useState(false);
    const [resetPwd, setResetPwd] = useState('');
    const [resetPwd2, setResetPwd2] = useState('');
    const [showResetPwd, setShowResetPwd] = useState(false);
    const [resetting, setResetting] = useState(false);

    useEffect(() => {
        const fetchUsers = async () => {
            try {
                const response = await usersAPI.getAll();
                setUsers(response.data);
            } catch (error) {
                console.error('Error fetching users:', error);
            } finally {
                setLoading(false);
            }
        };
        fetchUsers();
    }, []);

    useEffect(() => {
        const fetchPin = async () => {
            try {
                setPinLoading(true);
                const res = await settingsAPI.getBookingPin();
                setBookingPin(res.data?.pin || '');
            } catch (error) {
                console.error('Error fetching PIN:', error);
            } finally {
                setPinLoading(false);
            }
        };
        fetchPin();
    }, []);

    useEffect(() => {
        const fetchCompletionPin = async () => {
            try {
                setCompletionPinLoading(true);
                const res = await settingsAPI.getCompletionPin();
                setCompletionPin(res.data?.pin || '');
            } catch (error) {
                console.error('Error fetching completion PIN:', error);
            } finally {
                setCompletionPinLoading(false);
            }
        };
        fetchCompletionPin();
    }, []);

    const handleSaveCompletionPin = async () => {
        if (!newCompletionPin || newCompletionPin.length < 4) {
            toast.error('El PIN debe tener al menos 4 dígitos');
            return;
        }
        if (newCompletionPin !== confirmCompletionPin) {
            toast.error('Los PINs no coinciden');
            return;
        }
        try {
            setCompletionPinSaving(true);
            const res = await settingsAPI.updateCompletionPin(newCompletionPin);
            setCompletionPin(res.data?.pin || newCompletionPin);
            setNewCompletionPin('');
            setConfirmCompletionPin('');
            toast.success('PIN actualizado correctamente');
        } catch (error) {
            toast.error(error.response?.data?.detail || 'Error al actualizar PIN');
        } finally {
            setCompletionPinSaving(false);
        }
    };

    const handleSavePin = async () => {
        if (!newPin || newPin.length < 4) {
            toast.error('El PIN debe tener al menos 4 dígitos');
            return;
        }
        if (newPin !== confirmPin) {
            toast.error('Los PINs no coinciden');
            return;
        }
        try {
            setPinSaving(true);
            const res = await settingsAPI.updateBookingPin(newPin);
            setBookingPin(res.data?.pin || newPin);
            setNewPin('');
            setConfirmPin('');
            toast.success('PIN actualizado correctamente');
        } catch (error) {
            toast.error(error.response?.data?.detail || 'Error al actualizar PIN');
        } finally {
            setPinSaving(false);
        }
    };

    const handleRoleChange = async (userId, newRole) => {
        try {
            await usersAPI.updateRole(userId, newRole);
            setUsers(prev =>
                prev.map(u => u.id === userId ? { ...u, role: newRole } : u)
            );
            toast.success('Rol actualizado correctamente');
        } catch (error) {
            toast.error(error.response?.data?.detail || 'Error al actualizar rol');
        }
    };

    const openResetPassword = (u) => {
        setResetUser(u);
        setResetPwd('');
        setResetPwd2('');
        setShowResetPwd(false);
    };

    const handleResetPassword = async () => {
        if (resetPwd.length < 6) {
            toast.error('La contraseña debe tener al menos 6 caracteres');
            return;
        }
        if (resetPwd !== resetPwd2) {
            toast.error('Las contraseñas no coinciden');
            return;
        }
        try {
            setResetting(true);
            await usersAPI.resetPassword(resetUser.id, resetPwd);
            toast.success(`Contraseña actualizada para ${resetUser.name}`);
            setResetUser(null);
        } catch (error) {
            const detail = error.response?.data?.detail;
            toast.error(typeof detail === 'string' ? detail : 'No se pudo actualizar la contraseña');
        } finally {
            setResetting(false);
        }
    };

    const saveEdit = async () => {
        try {
            setSavingEdit(true);
            const { data } = await usersAPI.updateProfile(editUser.id, { name: editUser.name, username: editUser.username || null });
            setUsers(prev => prev.map(x => (x.id === editUser.id
                ? { ...x, name: data.name, username: data.username, email: x.email === x.username && data.username ? data.username : x.email } : x)));
            toast.success(data.message);
            setEditUser(null);
        } catch (error) {
            const detail = error.response?.data?.detail;
            toast.error(typeof detail === 'string' ? detail : 'No se pudo guardar');
        } finally {
            setSavingEdit(false);
        }
    };

    const savePin = async (remove = false) => {
        if (!remove) {
            if (!/^\d{10}$/.test(entryValue) && entryValue !== (pinUser?.entry_id || '')) { toast.error('El ID de entrada debe tener 10 dígitos'); return; }
            if (!(pinUser.has_pin && !pinValue) && !/^\d{4}$/.test(pinValue)) { toast.error('El PIN debe tener 4 dígitos'); return; }
        }
        setSavingPin(true);
        try {
            const res = await usersAPI.setPin(pinUser.id, remove ? {} : { entry_id: entryValue, pin: pinValue || null });
            setUsers(prev => prev.map(x => (x.id === pinUser.id ? { ...x, has_pin: res.data.has_pin, entry_id: res.data.entry_id } : x)));
            toast.success(res.data.message);
            setPinUser(null);
        } catch (error) {
            const detail = error.response?.data?.detail;
            toast.error(typeof detail === 'string' ? detail : 'No se pudo guardar el PIN');
        } finally {
            setSavingPin(false);
        }
    };

    const handleCreateUser = async () => {
        if (!newUser.name.trim() || (!newUser.email.trim() && !newUser.username.trim())) {
            toast.error('Escribe el nombre y el usuario o el correo');
            return;
        }
        if (newUser.password.length < 6) {
            toast.error('La contraseña debe tener al menos 6 caracteres');
            return;
        }
        if (newUser.role === 'tecnico' && (newUser.pin || newUser.entry_id)) {
            if (!/^\d{10}$/.test(newUser.entry_id)) { toast.error('El ID de entrada debe tener 10 dígitos'); return; }
            if (!/^\d{4}$/.test(newUser.pin)) { toast.error('El PIN debe tener 4 dígitos'); return; }
        }
        try {
            setCreatingUser(true);
            const res = await authAPI.register({
                name: newUser.name.trim(),
                email: newUser.email.trim().toLowerCase() || null,
                username: newUser.username.trim() || null,
                phone: newUser.phone.trim() || null,
                role: newUser.role,
                password: newUser.password,
                pin: newUser.role === 'tecnico' && newUser.pin ? newUser.pin : null,
                entry_id: newUser.role === 'tecnico' && newUser.entry_id ? newUser.entry_id : null,
            });
            setUsers(prev => [...prev, res.data.user]);
            const u = res.data.user;
            setCreatedAccess(u.role === 'tecnico' && newUser.pin
                ? { user_id: u.id, name: u.name, role: u.role, entry_id: u.entry_id || newUser.entry_id, pin: newUser.pin, phone: u.phone }
                : { user_id: u.id, name: u.name, role: u.role, email: u.email, username: u.username, password: newUser.password, phone: u.phone });
            setNewUser(emptyNewUser);
            toast.success(`Usuario ${res.data.user.name} creado como ${ROLE_LABELS[res.data.user.role] || res.data.user.role}`);
        } catch (error) {
            const detail = error.response?.data?.detail;
            toast.error(typeof detail === 'string' ? detail : 'No se pudo crear el usuario. Revisa que el correo sea válido.');
        } finally {
            setCreatingUser(false);
        }
    };

    const getRoleColor = (role) => {
        switch (role) {
            case 'admin': return 'text-red-500 bg-red-500/10';
            case 'asesor': return 'text-blue-500 bg-blue-500/10';
            case 'tecnico': return 'text-green-500 bg-green-500/10';
            case 'accesorios': return 'text-amber-500 bg-amber-500/10';
            case 'calidad': return 'text-violet-500 bg-violet-500/10';
            case 'seguridad': return 'text-sky-500 bg-sky-500/10';
            case 'liquidaciones': return 'text-emerald-500 bg-emerald-500/10';
            case 'gerencia': return 'text-yellow-500 bg-yellow-500/10';
            default: return 'text-gray-500 bg-gray-500/10';
        }
    };

    return (
        <div className="space-y-6" data-testid="settings-page">
            {/* Header */}
            <div>
                <h1 className="font-heading text-3xl md:text-4xl">Configuración</h1>
                <p className="text-muted-foreground">
                    Administra usuarios y configuraciones del sistema
                </p>
            </div>

            {/* Booking PIN Configuration */}
            <Card className="card-hover border-amber-500/30">
                <CardHeader>
                    <CardTitle className="font-heading text-xl flex items-center gap-2">
                        <KeyRound className="w-5 h-5 text-amber-400" />
                        PIN de Confirmación de Citas
                    </CardTitle>
                </CardHeader>
                <CardContent>
                    <p className="text-sm text-muted-foreground mb-4">
                        El PIN es solicitado al agendar una nueva cita para prevenir duplicados.
                        Compártelo solo con asesores autorizados.
                    </p>

                    <div className="space-y-4">
                        <div className="flex items-center gap-3 p-4 rounded-lg bg-muted/50 border border-border">
                            <div className="flex-1">
                                <p className="text-xs text-muted-foreground mb-1">PIN actual</p>
                                <p className="font-mono text-2xl font-bold tracking-widest text-amber-400" data-testid="current-pin-display">
                                    {pinLoading ? '••••' : (showPin ? bookingPin : '•'.repeat(bookingPin.length || 5))}
                                </p>
                            </div>
                            <Button
                                variant="ghost"
                                size="sm"
                                onClick={() => setShowPin(prev => !prev)}
                                data-testid="toggle-pin-visibility"
                            >
                                {showPin ? <EyeOff className="w-4 h-4" /> : <Eye className="w-4 h-4" />}
                            </Button>
                        </div>

                        <div className="grid sm:grid-cols-2 gap-3">
                            <div className="space-y-2">
                                <Label htmlFor="new-pin">Nuevo PIN (4-10 dígitos)</Label>
                                <Input
                                    id="new-pin"
                                    type="password"
                                    inputMode="numeric"
                                    maxLength={10}
                                    value={newPin}
                                    onChange={(e) => setNewPin(e.target.value.replace(/\D/g, ''))}
                                    placeholder="Nuevo PIN"
                                    data-testid="new-pin-input"
                                />
                            </div>
                            <div className="space-y-2">
                                <Label htmlFor="confirm-pin">Confirmar PIN</Label>
                                <Input
                                    id="confirm-pin"
                                    type="password"
                                    inputMode="numeric"
                                    maxLength={10}
                                    value={confirmPin}
                                    onChange={(e) => setConfirmPin(e.target.value.replace(/\D/g, ''))}
                                    placeholder="Repite el PIN"
                                    data-testid="confirm-pin-input"
                                />
                            </div>
                        </div>

                        <Button
                            onClick={handleSavePin}
                            disabled={pinSaving || !newPin || newPin !== confirmPin}
                            className="w-full sm:w-auto"
                            data-testid="save-pin-btn"
                        >
                            <KeyRound className="w-4 h-4 mr-2" />
                            {pinSaving ? 'Guardando...' : 'Actualizar PIN'}
                        </Button>
                    </div>
                </CardContent>
            </Card>

            {/* Completion PIN Configuration */}
            <Card className="card-hover border-green-500/30">
                <CardHeader>
                    <CardTitle className="font-heading text-xl flex items-center gap-2">
                        <KeyRound className="w-5 h-5 text-green-400" />
                        PIN de Completar Servicio
                    </CardTitle>
                </CardHeader>
                <CardContent>
                    <p className="text-sm text-muted-foreground mb-4">
                        Solicitado al coordinador al marcar un servicio como completado al liberar la bahía.
                    </p>

                    <div className="space-y-4">
                        <div className="flex items-center gap-3 p-4 rounded-lg bg-muted/50 border border-border">
                            <div className="flex-1">
                                <p className="text-xs text-muted-foreground mb-1">PIN actual</p>
                                <p className="font-mono text-2xl font-bold tracking-widest text-green-400" data-testid="current-completion-pin-display">
                                    {completionPinLoading ? '••••' : (showCompletionPin ? completionPin : '•'.repeat(completionPin.length || 5))}
                                </p>
                            </div>
                            <Button
                                variant="ghost"
                                size="sm"
                                onClick={() => setShowCompletionPin(prev => !prev)}
                                data-testid="toggle-completion-pin-visibility"
                            >
                                {showCompletionPin ? <EyeOff className="w-4 h-4" /> : <Eye className="w-4 h-4" />}
                            </Button>
                        </div>

                        <div className="grid sm:grid-cols-2 gap-3">
                            <div className="space-y-2">
                                <Label htmlFor="new-completion-pin">Nuevo PIN (4-10 dígitos)</Label>
                                <Input
                                    id="new-completion-pin"
                                    type="password"
                                    inputMode="numeric"
                                    maxLength={10}
                                    value={newCompletionPin}
                                    onChange={(e) => setNewCompletionPin(e.target.value.replace(/\D/g, ''))}
                                    placeholder="Nuevo PIN"
                                    data-testid="new-completion-pin-input"
                                />
                            </div>
                            <div className="space-y-2">
                                <Label htmlFor="confirm-completion-pin">Confirmar PIN</Label>
                                <Input
                                    id="confirm-completion-pin"
                                    type="password"
                                    inputMode="numeric"
                                    maxLength={10}
                                    value={confirmCompletionPin}
                                    onChange={(e) => setConfirmCompletionPin(e.target.value.replace(/\D/g, ''))}
                                    placeholder="Repite el PIN"
                                    data-testid="confirm-completion-pin-input"
                                />
                            </div>
                        </div>

                        <Button
                            onClick={handleSaveCompletionPin}
                            disabled={completionPinSaving || !newCompletionPin || newCompletionPin !== confirmCompletionPin}
                            className="w-full sm:w-auto bg-green-600 hover:bg-green-700"
                            data-testid="save-completion-pin-btn"
                        >
                            <KeyRound className="w-4 h-4 mr-2" />
                            {completionPinSaving ? 'Guardando...' : 'Actualizar PIN'}
                        </Button>
                    </div>
                </CardContent>
            </Card>

            <DiscountCodesSection />

            <CallbellSettingsCard />
            <CoordinatorPinCard />
            <DeleteUserPinCard />
            <BulkTechniciansCard onDone={() => usersAPI.getAll().then(res => setUsers(res.data)).catch(() => {})} />

            {/* Crear usuario */}
            <Card className="card-hover" data-testid="create-user-card">
                <CardHeader>
                    <CardTitle className="font-heading text-xl flex items-center gap-2">
                        <UserPlus className="w-5 h-5 text-primary" />
                        Crear usuario
                    </CardTitle>
                </CardHeader>
                <CardContent className="space-y-4">
                    <p className="text-sm text-muted-foreground">
                        El rol <b>Accesorios</b> recibe las solicitudes de accesorios de cada orden, las despacha del inventario y las entrega al técnico instalador.
                        El rol <b>Calidad</b> revisa cada vehículo terminado con el cuestionario, fotos y video. El <b>Jefe de Seguridad</b> recibe los certificados de salida y registra la salida en portería.
                        El <b>Coordinador de Liquidaciones</b> aprueba y paga los cobros que los técnicos envían por cada servicio terminado.
                    </p>
                    <div className="grid sm:grid-cols-2 gap-3">
                        <div className="space-y-2">
                            <Label htmlFor="new-user-name">Nombre *</Label>
                            <Input id="new-user-name" value={newUser.name} onChange={(e) => setNewUser(u => ({ ...u, name: e.target.value }))} data-testid="new-user-name" />
                        </div>
                        <div className="space-y-2">
                            <Label htmlFor="new-user-username">Usuario para entrar</Label>
                            <Input id="new-user-username" autoCapitalize="none" autoComplete="off" placeholder="Ej. frankn"
                                value={newUser.username} onChange={(e) => setNewUser(u => ({ ...u, username: e.target.value.toLowerCase().replace(/\s/g, '') }))} data-testid="new-user-username" />
                        </div>
                        <div className="space-y-2">
                            <Label htmlFor="new-user-email">Correo {newUser.username.trim() ? '(opcional)' : '*'}</Label>
                            <Input id="new-user-email" type="email" value={newUser.email} onChange={(e) => setNewUser(u => ({ ...u, email: e.target.value }))} data-testid="new-user-email" />
                        </div>
                        <p className="sm:col-span-2 -mt-1 text-xs text-muted-foreground">Entra con el usuario o con el correo. Si no tiene correo, basta con el usuario.</p>
                        <div className="space-y-2">
                            <Label htmlFor="new-user-phone">Teléfono</Label>
                            <Input id="new-user-phone" value={newUser.phone} onChange={(e) => setNewUser(u => ({ ...u, phone: e.target.value }))} />
                        </div>
                        <div className="space-y-2">
                            <Label>Rol *</Label>
                            <Select value={newUser.role} onValueChange={(value) => setNewUser(u => ({ ...u, role: value }))}>
                                <SelectTrigger data-testid="new-user-role"><SelectValue /></SelectTrigger>
                                <SelectContent>
                                    {Object.entries(ROLE_LABELS).map(([value, label]) => (
                                        <SelectItem key={value} value={value}>{label}</SelectItem>
                                    ))}
                                </SelectContent>
                            </Select>
                        </div>
                        {newUser.role === 'tecnico' && (
                            <div className="sm:col-span-2 grid grid-cols-2 gap-3">
                                <div className="space-y-2">
                                    <Label htmlFor="new-user-entry">ID de entrada (10 dígitos)</Label>
                                    <div className="flex gap-2">
                                        <Input id="new-user-entry" inputMode="numeric" maxLength={10} autoComplete="off" value={newUser.entry_id}
                                            onChange={(e) => setNewUser(u => ({ ...u, entry_id: e.target.value.replace(/\D/g, '').slice(0, 10) }))}
                                            placeholder="Ej. 463256" className="font-mono tracking-widest" data-testid="new-user-entry" />
                                        <Button type="button" variant="outline" onClick={() => setNewUser(u => ({ ...u, entry_id: randomEntryId() }))}>Generar</Button>
                                    </div>
                                </div>
                                <div className="space-y-2">
                                    <Label htmlFor="new-user-pin">PIN (4 dígitos)</Label>
                                    <Input id="new-user-pin" inputMode="numeric" maxLength={4} autoComplete="off" value={newUser.pin}
                                        onChange={(e) => setNewUser(u => ({ ...u, pin: e.target.value.replace(/\D/g, '').slice(0, 4) }))}
                                        placeholder="Ej. 1111" className="w-32 font-mono tracking-widest" data-testid="new-user-pin" />
                                </div>
                                <p className="col-span-2 text-xs text-muted-foreground">Con el ID de entrada y el PIN el técnico entra desde "Ingreso de técnicos con PIN" en el login.</p>
                            </div>
                        )}
                        <div className="space-y-2 sm:col-span-2">
                            <Label htmlFor="new-user-password">Contraseña * (mínimo 6 caracteres)</Label>
                            <Input id="new-user-password" type="password" autoComplete="new-password" value={newUser.password} onChange={(e) => setNewUser(u => ({ ...u, password: e.target.value }))} data-testid="new-user-password" />
                        </div>
                    </div>
                    <Button onClick={handleCreateUser} disabled={creatingUser} className="w-full sm:w-auto" data-testid="create-user-btn">
                        <UserPlus className="w-4 h-4 mr-2" />
                        {creatingUser ? 'Creando...' : 'Crear usuario'}
                    </Button>
                    <AccessShareCard accesses={createdAccess ? [createdAccess] : []} onClose={() => setCreatedAccess(null)} />
                </CardContent>
            </Card>

            {/* User Management */}
            <Card className="card-hover">
                <CardHeader>
                    <CardTitle className="font-heading text-xl flex items-center gap-2">
                        <Users className="w-5 h-5 text-primary" />
                        Gestión de Usuarios
                    </CardTitle>
                </CardHeader>
                <CardContent>
                    {loading ? (
                        <div className="flex justify-center py-8">
                            <div className="animate-spin rounded-full h-8 w-8 border-b-2 border-primary"></div>
                        </div>
                    ) : (
                        <div className="space-y-3">
                            {users.map((u) => (
                                <div 
                                    key={u.id}
                                    className="flex items-center justify-between p-4 rounded-lg bg-muted/50"
                                    data-testid={`user-row-${u.id}`}
                                >
                                    <div className="flex items-center gap-3">
                                        <div className={`w-10 h-10 rounded-full flex items-center justify-center ${getRoleColor(u.role)}`}>
                                            <User className="w-5 h-5" />
                                        </div>
                                        <div>
                                            <p className="font-medium">{u.name}</p>
                                            <p className="text-sm text-muted-foreground">{u.username ? <>Usuario: <b>{u.username}</b>{u.email !== u.username ? ` · ${u.email}` : ''}</> : u.email}</p>
                                        </div>
                                    </div>
                                    <div className="flex items-center gap-3">
                                        {u.id === user?.id ? (
                                            <span className={`px-3 py-1 rounded-full text-sm font-medium ${getRoleColor(u.role)}`}>
                                                {ROLE_LABELS[u.role]}
                                            </span>
                                        ) : (
                                            <Select
                                                value={u.role}
                                                onValueChange={(value) => handleRoleChange(u.id, value)}
                                            >
                                                <SelectTrigger className="w-40" data-testid={`role-select-${u.id}`}>
                                                    <SelectValue />
                                                </SelectTrigger>
                                                <SelectContent>
                                                    {Object.entries(ROLE_LABELS).map(([value, label]) => (
                                                        <SelectItem key={value} value={value}>{label}</SelectItem>
                                                    ))}
                                                </SelectContent>
                                            </Select>
                                        )}
                                        {u.role === 'tecnico' && (
                                            <Button variant="outline" size="sm" onClick={() => { setPinUser(u); setPinValue(''); setEntryValue(u.entry_id || ''); }} data-testid={`pin-btn-${u.id}`}>
                                                <Hash className="w-4 h-4 sm:mr-1" />
                                                <span className="hidden sm:inline">{u.has_pin ? `ID ${u.entry_id || '—'} · PIN` : 'Asignar ID y PIN'}</span>
                                            </Button>
                                        )}
                                        <Button variant="outline" size="sm" onClick={() => setEditUser({ id: u.id, name: u.name, username: u.username || '', email: u.email })} data-testid={`edit-user-btn-${u.id}`}>
                                            <Pencil className="w-4 h-4 sm:mr-1" />
                                            <span className="hidden sm:inline">Editar</span>
                                        </Button>
                                        <Button
                                            variant="outline"
                                            size="sm"
                                            onClick={() => openResetPassword(u)}
                                            data-testid={`reset-password-btn-${u.id}`}
                                        >
                                            <LockKeyhole className="w-4 h-4 sm:mr-1" />
                                            <span className="hidden sm:inline">Restablecer contraseña</span>
                                        </Button>
                                        {u.id !== user?.id && (
                                            <DeleteUserButton target={u} onDeleted={(id) => setUsers(prev => prev.filter(x => x.id !== id))} />
                                        )}
                                    </div>
                                </div>
                            ))}
                        </div>
                    )}
                </CardContent>
            </Card>

            <Dialog open={!!pinUser} onOpenChange={(v) => !v && !savingPin && setPinUser(null)}>
                <DialogContent className="max-w-sm" data-testid="pin-dialog">
                    <DialogHeader>
                        <DialogTitle>Acceso de {pinUser?.name}</DialogTitle>
                        <DialogDescription>
                            El técnico entra desde "Ingreso de técnicos con PIN" marcando su ID de entrada y su PIN.
                        </DialogDescription>
                    </DialogHeader>
                    <div className="space-y-1">
                        <Label>ID de entrada (10 dígitos)</Label>
                        <div className="flex gap-2">
                            <Input inputMode="numeric" maxLength={10} autoComplete="off" value={entryValue}
                                onChange={(e) => setEntryValue(e.target.value.replace(/\D/g, '').slice(0, 10))}
                                placeholder="10 dígitos" className="font-mono text-xl tracking-[0.2em] text-center" data-testid="entry-input" />
                            <Button type="button" variant="outline" onClick={() => setEntryValue(randomEntryId())} data-testid="entry-generate">Generar</Button>
                        </div>
                    </div>
                    <div className="space-y-1">
                        <Label>{pinUser?.has_pin ? 'Nuevo PIN (déjalo vacío para no cambiarlo)' : 'PIN (4 dígitos)'}</Label>
                        <Input inputMode="numeric" maxLength={4} autoComplete="off" value={pinValue}
                            onChange={(e) => setPinValue(e.target.value.replace(/\D/g, '').slice(0, 4))}
                            placeholder="4 dígitos" className="font-mono text-xl tracking-[0.5em] text-center" data-testid="pin-input" />
                    </div>
                    <DialogFooter className="gap-2">
                        {pinUser?.has_pin && (
                            <Button variant="ghost" className="text-red-500" onClick={() => savePin(true)} disabled={savingPin}>Quitar acceso</Button>
                        )}
                        <Button onClick={() => savePin(false)} disabled={savingPin || entryValue.length !== 6 || (!pinUser?.has_pin && pinValue.length !== 4)} data-testid="pin-save">
                            {savingPin ? 'Guardando...' : 'Guardar acceso'}
                        </Button>
                    </DialogFooter>
                </DialogContent>
            </Dialog>

            <Dialog open={!!editUser} onOpenChange={(v) => !v && !savingEdit && setEditUser(null)}>
                <DialogContent className="max-w-sm" data-testid="edit-user-dialog">
                    <DialogHeader>
                        <DialogTitle className="font-heading text-xl">Editar usuario</DialogTitle>
                        <DialogDescription>{editUser?.email !== editUser?.username ? editUser?.email : 'Cuenta sin correo'}</DialogDescription>
                    </DialogHeader>
                    {editUser && (
                        <div className="space-y-3">
                            <div className="space-y-2">
                                <Label htmlFor="edit-user-name">Nombre completo</Label>
                                <Input id="edit-user-name" value={editUser.name} onChange={(e) => setEditUser(u => ({ ...u, name: e.target.value }))} data-testid="edit-user-name" />
                            </div>
                            <div className="space-y-2">
                                <Label htmlFor="edit-user-username">Usuario para entrar</Label>
                                <Input id="edit-user-username" autoCapitalize="none" autoComplete="off" placeholder="Ej. msanchez" value={editUser.username}
                                    onChange={(e) => setEditUser(u => ({ ...u, username: e.target.value.toLowerCase().replace(/\s/g, '') }))} data-testid="edit-user-username" />
                                <p className="text-xs text-muted-foreground">La contraseña no cambia. Si tiene correo, puede seguir entrando con el correo.</p>
                            </div>
                            <div className="flex flex-col-reverse sm:flex-row gap-2">
                                <Button variant="outline" className="sm:flex-1" onClick={() => setEditUser(null)} disabled={savingEdit}>Cancelar</Button>
                                <Button className="sm:flex-1" onClick={saveEdit} disabled={savingEdit || editUser.name.trim().length < 3} data-testid="edit-user-save">
                                    {savingEdit ? 'Guardando...' : 'Guardar'}
                                </Button>
                            </div>
                        </div>
                    )}
                </DialogContent>
            </Dialog>

            <Dialog open={!!resetUser} onOpenChange={(v) => !v && !resetting && setResetUser(null)}>
                <DialogContent className="max-w-sm" data-testid="reset-password-dialog">
                    <DialogHeader>
                        <DialogTitle className="font-heading text-xl">Restablecer contraseña</DialogTitle>
                        <DialogDescription>{resetUser?.name} · {resetUser?.email}</DialogDescription>
                    </DialogHeader>
                    <div className="space-y-3">
                        <div className="space-y-2">
                            <Label htmlFor="reset-pwd">Nueva contraseña (mínimo 6 caracteres)</Label>
                            <div className="flex gap-2">
                                <Input
                                    id="reset-pwd"
                                    type={showResetPwd ? 'text' : 'password'}
                                    autoComplete="new-password"
                                    value={resetPwd}
                                    onChange={(e) => setResetPwd(e.target.value)}
                                    data-testid="reset-password-input"
                                />
                                <Button type="button" variant="ghost" size="icon" onClick={() => setShowResetPwd(v => !v)} aria-label="Mostrar contraseña">
                                    {showResetPwd ? <EyeOff className="w-4 h-4" /> : <Eye className="w-4 h-4" />}
                                </Button>
                            </div>
                        </div>
                        <div className="space-y-2">
                            <Label htmlFor="reset-pwd2">Confirmar contraseña</Label>
                            <Input
                                id="reset-pwd2"
                                type={showResetPwd ? 'text' : 'password'}
                                autoComplete="new-password"
                                value={resetPwd2}
                                onChange={(e) => setResetPwd2(e.target.value)}
                                onKeyDown={(e) => e.key === 'Enter' && handleResetPassword()}
                                data-testid="reset-password-confirm"
                            />
                        </div>
                        <p className="text-xs text-muted-foreground">La contraseña anterior deja de funcionar de inmediato. Comunícale la nueva al usuario.</p>
                        <div className="flex flex-col-reverse sm:flex-row gap-2">
                            <Button variant="outline" className="sm:flex-1" onClick={() => setResetUser(null)} disabled={resetting}>Cancelar</Button>
                            <Button className="sm:flex-1" onClick={handleResetPassword} disabled={resetting} data-testid="reset-password-save">
                                {resetting ? 'Guardando...' : 'Guardar contraseña'}
                            </Button>
                        </div>
                    </div>
                </DialogContent>
            </Dialog>

            {/* System Info */}
            <Card className="card-hover">
                <CardHeader>
                    <CardTitle className="font-heading text-xl flex items-center gap-2">
                        <SettingsIcon className="w-5 h-5 text-primary" />
                        Información del Sistema
                    </CardTitle>
                </CardHeader>
                <CardContent>
                    <div className="grid md:grid-cols-2 gap-4">
                        <div className="p-4 rounded-lg bg-muted/50">
                            <p className="text-sm text-muted-foreground mb-1">Versión</p>
                            <p className="font-mono font-medium">1.0.0</p>
                        </div>
                        <div className="p-4 rounded-lg bg-muted/50">
                            <p className="text-sm text-muted-foreground mb-1">Total Usuarios</p>
                            <p className="font-heading text-2xl">{users.length}</p>
                        </div>
                    </div>
                </CardContent>
            </Card>

            <SedesSection />
            <CarSeriesSection />
            <ServiceExtrasSection />
            <TechnicianRolesSection />
        </div>
    );
};

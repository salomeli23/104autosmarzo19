import React, { useState, useEffect } from 'react';
import { InstallAppGate } from './InstallAppGate';
import { ChangePinDialog } from './ChangePinDialog';
import { ForcePasswordChange } from './ForcePasswordChange';
import { ChangePasswordDialog } from './ChangePasswordDialog';
import { Link, useLocation, useNavigate } from 'react-router-dom';
import { useAuth } from '../context/AuthContext';
import { useTheme } from '../context/ThemeContext';
import { alertsAPI } from '../lib/api';
import { cn, ROLE_LABELS, roleAllowed } from '../lib/utils';
import { Button } from './ui/button';
import { Badge } from './ui/badge';
import { Sheet, SheetContent, SheetTrigger } from './ui/sheet';
import {
    DropdownMenu,
    DropdownMenuContent,
    DropdownMenuItem,
    DropdownMenuSeparator,
    DropdownMenuTrigger,
} from './ui/dropdown-menu';
import {
    LayoutDashboard,
    Calendar,
    Car,
    ClipboardCheck,
    FileText,
    Wrench,
    Bell,
    Settings,
    LogOut,
    KeyRound,
    Menu,
    Sun,
    Moon,
    User,
    ChevronRight,
    UserPlus,
    QrCode,
    Scissors,
    Boxes,
    ShieldCheck,
    Warehouse,
    Receipt,
    LogOut as LogOutIcon,
    FileSignature,
    PackageCheck,
    BadgeCheck,
    HandCoins,
    Landmark,
    BadgeDollarSign,
    Wallet,
    FileSpreadsheet,
    FileCheck2,
    BellRing,
    ListOrdered,
    FilePen, PanelLeftClose, PanelLeftOpen, LockKeyhole, ChevronUp, Zap, ScanLine, Camera, Library } from 'lucide-react';

const LOGO_URL = "https://customer-assets-v7afamib.emergentagent.net/job_b82a71c1-21ff-43aa-b9e3-58e664ba5004/artifacts/bi9tgemi_Recurso%203%402x.png";

const navItems = [
    { path: '/consolidacion', label: 'Consolidación de servicios', short: 'Consolidación', icon: ClipboardCheck, roles: ['gerencia', 'admin'] },
    { path: '/dashboard', label: 'Dashboard', icon: LayoutDashboard, roles: ['admin', 'coordinador', 'tecnico', 'facturacion', 'corte', 'accesorios', 'seguridad', 'liquidaciones'] },
    { path: '/settings', label: 'Configuración', icon: Settings, roles: ['admin'] },
    { path: '/appointments', label: 'Agendamiento', icon: Calendar, roles: ['admin', 'asesor'] },
    {
        path: '/checkin', label: 'Check-in / Ingreso', icon: QrCode, roles: ['admin', 'asesor', 'calidad'],
        children: [
            { path: '/priorizar-checkin', label: 'Priorizar check-in', icon: Zap, roles: ['admin'] },
        ],
    },
    { path: '/registro-foto', label: 'Registrar vehículo (foto)', short: 'Foto', icon: Camera, roles: ['calidad'] },
    { path: '/inspections', label: 'Registro 360°', icon: ScanLine, roles: ['calidad'] },
    { path: '/biblioteca', label: 'Biblioteca de autos', short: 'Biblioteca', icon: Library, roles: ['calidad'] },
    { path: '/vehicles', label: 'Vehículos', icon: Car, roles: ['admin', 'coordinador'] },
    { path: '/auto-asignar', label: 'Autos por Asignar', icon: UserPlus, roles: ['admin', 'coordinador'] },
    {
        path: '/cutting', label: 'Corte de Piezas', icon: Scissors, roles: ['admin', 'corte', 'coordinador'],
        children: [
            { path: '/cutting/alertas', label: 'Alertas de rollos', icon: BellRing, roles: ['admin', 'corte', 'coordinador'] },
        ],
    },
    { path: '/technician', label: 'Mis Servicios', short: 'Servicios', icon: Wrench, roles: ['admin', 'tecnico'] },
    { path: '/mis-pagos', label: 'Mis pagos', short: 'Pagos', icon: Wallet, roles: ['tecnico'] },
    // Facturación (/billing) oculta del menú; la ruta sigue disponible
    {
        path: '/pagos', label: 'Pagos', icon: Receipt, roles: ['admin', 'facturacion', 'coordinador'],
        children: [
            { path: '/pagos/comprobantes', label: 'Comprobantes', icon: FileCheck2, roles: ['admin', 'gerencia'] },
        ],
    },
    { path: '/facturacion-electronica', label: 'Clientes por Facturar', icon: FileSignature, roles: ['admin', 'facturacion', 'coordinador'] },
    { path: '/retenciones', label: 'Retenciones', icon: Landmark, roles: ['admin', 'facturacion', 'coordinador'] },
    { path: '/calidad', label: 'Control de Calidad', icon: BadgeCheck, roles: ['admin', 'calidad', 'coordinador'] },
    { path: '/liquidaciones', label: 'Liquidaciones', icon: HandCoins, roles: ['admin', 'liquidaciones'] },
    { path: '/mis-comisiones', label: 'Mis Comisiones', short: 'Comisiones', icon: BadgeDollarSign, roles: ['asesor'] },
    { path: '/reportes', label: 'Reportes', icon: FileSpreadsheet, roles: ['admin', 'liquidaciones', 'facturacion', 'coordinador', 'gerencia'] },
    { path: '/autos-salida', label: 'Listo para Entrega', icon: LogOutIcon, roles: ['admin', 'facturacion', 'coordinador', 'seguridad'] },
    { path: '/quotes', label: 'Cotizaciones', icon: FileText, roles: ['admin'] },
    { path: '/service-orders', label: 'Órdenes', icon: Wrench, roles: ['admin', 'coordinador', 'facturacion'] },
    { path: '/postventa', label: 'Postventa / Garantías', icon: ShieldCheck, roles: ['admin', 'coordinador'] },
    { path: '/accesorios', label: 'Accesorios', icon: PackageCheck, roles: ['admin', 'accesorios', 'coordinador'] },
    { path: '/inventory', label: 'Inventario', icon: Boxes, roles: ['admin', 'coordinador', 'corte'] },
    { path: '/aprobacion-cortes', label: 'Aprobación de cortes', icon: ShieldCheck, roles: ['admin'] },
    { path: '/priorizar', label: 'Priorizar', icon: ListOrdered, roles: ['admin'] },
];

// El coordinador solo ve su flujo de trabajo, en orden: cada opción es un paso del proceso
const COORDINATOR_FLOW = [
    { path: '/appointments', label: 'Agendamiento', short: 'Agenda', icon: Calendar },
    { path: '/checkin', label: 'Check-in / Ingreso', short: 'Check-in', icon: QrCode },
    { path: '/auto-asignar', label: 'Autos por asignar', short: 'Asignar', icon: UserPlus },
    { path: '/aprobacion-cortes', label: 'Aprobación de cortes', short: 'Aprobar', icon: ShieldCheck },
    { path: '/priorizar', label: 'Priorizar', short: 'Priorizar', icon: ListOrdered },
    { path: '/service-orders', label: 'Actualizar órdenes', short: 'Órdenes', icon: FilePen },
    { path: '/autos-salida', label: 'Listos para entrega', short: 'Entrega', icon: LogOutIcon },
    { path: '/reportes', label: 'Reportes', short: 'Reportes', icon: FileSpreadsheet },
].map((item, i, all) => ({ ...item, step: i + 1, last: i === all.length - 1, roles: ['coordinador'] }));
// Inicio del coordinador (resumen rápido) va antes de los pasos
// Priorizar check-in va debajo del paso Check-in, sin número propio
COORDINATOR_FLOW.splice(COORDINATOR_FLOW.findIndex(i => i.path === '/checkin') + 1, 0,
    { path: '/priorizar-checkin', label: 'Priorizar check-in', short: 'Priorizar', icon: Zap, sub: true, roles: ['coordinador'] });
COORDINATOR_FLOW.unshift({ path: '/inicio-coordinador', label: 'Inicio', short: 'Inicio', icon: LayoutDashboard, roles: ['coordinador'] });

export const Layout = ({ children }) => {
    const { user, logout } = useAuth();
    const { theme, toggleTheme } = useTheme();
    const location = useLocation();
    const navigate = useNavigate();
    const [unreadCount, setUnreadCount] = useState(0);
    const [mobileOpen, setMobileOpen] = useState(false);
    const [pinOpen, setPinOpen] = useState(false);
    const [pwOpen, setPwOpen] = useState(false);
    // Menú izquierdo escondido (solo íconos) para ver más contenido; se recuerda en este navegador
    const [collapsed, setCollapsed] = useState(() => {
        try { return localStorage.getItem('sidebar_collapsed') === '1'; } catch { return false; }
    });
    const toggleSidebar = () => setCollapsed(c => {
        try { localStorage.setItem('sidebar_collapsed', c ? '0' : '1'); } catch { /* sin almacenamiento */ }
        return !c;
    });

    useEffect(() => {
        const fetchUnreadCount = async () => {
            try {
                const response = await alertsAPI.getUnreadCount();
                setUnreadCount(response.data.count);
            } catch (error) {
                console.error('Error fetching notifications:', error);
            }
        };

        if (user) {
            fetchUnreadCount();
            const interval = setInterval(fetchUnreadCount, 30000);
            return () => clearInterval(interval);
        }
    }, [user]);

    // Submenús: los hijos van debajo del padre; si el rol solo ve el hijo, el padre queda como título sin enlace
    const filteredNavItems = user?.role === 'coordinador' ? COORDINATOR_FLOW : navItems.flatMap(item => {
        const allowed = (it) => roleAllowed(user?.role, it.roles, it.path === '/settings');
        const kids = (item.children || []).filter(allowed).map(c => ({ ...c, sub: true }));
        if (allowed(item)) return [item, ...kids];
        return kids.length ? [{ ...item, header: true }, ...kids] : [];
    });

    const handleLogout = () => {
        logout();
        navigate('/login');
    };

    // Opciones de la cuenta: PIN, contraseña y salir (en la barra de arriba y al tocar el nombre en el menú)
    const showPin = true; // todos tienen PIN personal de 5 dígitos
    const AccountItems = () => (
        <>
            <div className="px-2 py-1.5">
                <p className="text-sm font-medium">{user?.name}</p>
                <p className="text-xs text-muted-foreground">{user?.username ? `Usuario: ${user.username}` : user?.email}</p>
            </div>
            <DropdownMenuSeparator />
            {showPin && (
                <DropdownMenuItem onClick={() => setPinOpen(true)} data-testid="change-pin-btn">
                    <KeyRound className="w-4 h-4 mr-2" />
                    Cambiar mi PIN
                </DropdownMenuItem>
            )}
            {user?.role !== 'tecnico' && (
                <DropdownMenuItem onClick={() => setPwOpen(true)} data-testid="change-password-btn">
                    <LockKeyhole className="w-4 h-4 mr-2" />
                    Cambiar contraseña
                </DropdownMenuItem>
            )}
            <DropdownMenuSeparator />
            <DropdownMenuItem onClick={handleLogout} className="text-red-400 focus:text-red-400" data-testid="logout-btn">
                <LogOut className="w-4 h-4 mr-2" />
                Cerrar sesión
            </DropdownMenuItem>
        </>
    );
    // Tarjeta del usuario abajo en el menú: al tocarla abre las opciones de la cuenta
    const UserCard = ({ compact = false, onPick }) => (
        <DropdownMenu>
            <DropdownMenuTrigger asChild>
                {compact ? (
                    <button type="button" className="w-10 h-10 mx-auto rounded-full bg-primary/20 flex items-center justify-center hover:ring-2 hover:ring-primary/50"
                        title={`${user?.name} · ${ROLE_LABELS[user?.role] || user?.role}`} aria-label="Opciones de la cuenta" data-testid="sidebar-user-btn">
                        <User className="w-5 h-5 text-primary" />
                    </button>
                ) : (
                    <button type="button" className="w-full flex items-center gap-3 p-3 rounded-lg bg-muted/50 hover:bg-muted text-left transition-colors"
                        aria-label="Opciones de la cuenta" data-testid="sidebar-user-btn">
                        <div className="w-10 h-10 shrink-0 rounded-full bg-primary/20 flex items-center justify-center">
                            <User className="w-5 h-5 text-primary" />
                        </div>
                        <div className="flex-1 min-w-0">
                            <p className="text-sm font-medium truncate">{user?.name}</p>
                            <p className="text-xs text-muted-foreground">{ROLE_LABELS[user?.role] || user?.role}</p>
                        </div>
                        <ChevronUp className="w-4 h-4 text-muted-foreground shrink-0" />
                    </button>
                )}
            </DropdownMenuTrigger>
            <DropdownMenuContent side="top" align="start" className="w-60" onClick={onPick}>
                {AccountItems()}
            </DropdownMenuContent>
        </DropdownMenu>
    );

    const NavLink = ({ item, mobile = false, compact = false }) => {
        const isActive = location.pathname === item.path;
        const Icon = item.icon;
        if (compact) {
            // Menú escondido: solo el ícono (o el número del paso), con el nombre al pasar el mouse
            if (item.header) return <div className="mx-3 my-2 border-t border-border" aria-hidden />;
            return (
                <Link to={item.path} title={item.label} aria-label={item.label} data-testid={`nav-${item.path.slice(1)}`}
                    className={cn("flex items-center justify-center h-10 w-10 mx-auto rounded-lg transition-all",
                        isActive ? "bg-primary text-primary-foreground" : "text-muted-foreground hover:bg-muted hover:text-foreground")}>
                    {item.step ? <span className="text-xs font-bold">{item.step}</span> : <Icon className={item.sub ? "w-4 h-4" : "w-5 h-5"} />}
                </Link>
            );
        }
        if (item.step) {
            // Paso del flujo del coordinador: número + línea que lo une con el siguiente
            return (
                <Link
                    to={item.path}
                    onClick={() => mobile && setMobileOpen(false)}
                    className={cn(
                        "relative flex items-center gap-3 px-3 py-2.5 rounded-lg transition-all touch-target",
                        isActive ? "bg-primary text-primary-foreground font-semibold" : "text-muted-foreground hover:bg-muted hover:text-foreground"
                    )}
                    data-testid={`nav-${item.path.slice(1)}`}
                >
                    {!item.last && <span className="absolute left-[1.55rem] top-[2.4rem] h-[calc(100%-1.6rem)] w-0.5 bg-primary/30" aria-hidden />}
                    <span className={cn(
                        "relative z-10 w-7 h-7 shrink-0 rounded-full border-2 flex items-center justify-center text-xs font-bold",
                        isActive ? "border-primary-foreground bg-primary-foreground text-primary" : "border-primary/50 bg-card text-primary"
                    )}>{item.step}</span>
                    <span className="leading-tight">{item.label}</span>
                    {isActive ? <ChevronRight className="w-4 h-4 ml-auto shrink-0" /> : <Icon className="w-4 h-4 ml-auto shrink-0 opacity-60" />}
                </Link>
            );
        }
        if (item.header) {
            return (
                <div className="flex items-center gap-3 px-4 pt-3 pb-1 text-xs font-semibold uppercase tracking-wider text-muted-foreground">
                    <Icon className="w-4 h-4" /> <span>{item.label}</span>
                </div>
            );
        }
        
        return (
            <Link
                to={item.path}
                onClick={() => mobile && setMobileOpen(false)}
                className={cn(
                    "flex items-center gap-3 px-4 py-3 rounded-lg transition-all touch-target",
                    item.sub && "ml-6 py-2 text-sm",
                    isActive 
                        ? "bg-primary text-primary-foreground font-semibold" 
                        : "text-muted-foreground hover:bg-muted hover:text-foreground"
                )}
                data-testid={`nav-${item.path.slice(1)}`}
            >
                <Icon className="w-5 h-5" />
                <span>{item.label}</span>
                {isActive && <ChevronRight className="w-4 h-4 ml-auto" />}
            </Link>
        );
    };

    return (
        <div className="min-h-screen bg-background noise-texture">
            {/* Desktop Sidebar */}
            <aside className={cn("hidden md:flex md:flex-col md:fixed md:inset-y-0 border-r border-border bg-card transition-[width] duration-200 z-30",
                collapsed ? "md:w-16" : "md:w-64")} data-testid="sidebar" data-collapsed={collapsed ? '1' : '0'}>
                <div className="flex flex-col flex-1 min-h-0 pt-5 pb-4">
                    {/* Logo */}
                    <div className={cn("flex items-center justify-center mb-6", collapsed ? "px-2" : "px-4")}>
                        <img 
                            src={LOGO_URL} 
                            alt="Polarizados Manager" 
                            className={cn("w-auto object-contain", collapsed ? "h-8" : "h-16")}
                        />
                    </div>

                    {/* Navigation */}
                    <nav className={cn("flex-1 space-y-1 overflow-y-auto", collapsed ? "px-2" : "px-3")}>
                        {user?.role === 'coordinador' && !collapsed && <p className="px-3 pb-2 text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">Flujo del coordinador</p>}
                        {filteredNavItems.map(item => (
                            <NavLink key={item.path} item={item} compact={collapsed} />
                        ))}
                    </nav>

                    {/* User section */}
                    <div className={cn("mt-auto pt-2", collapsed ? "px-2" : "px-3")}>
                        {UserCard({ compact: collapsed })}
                    </div>
                </div>
            </aside>

            {/* Main content */}
            <div className={cn("transition-[padding] duration-200", collapsed ? "md:pl-16" : "md:pl-64")}>
                {/* Top header */}
                <header className="sticky top-0 z-40 glass-header pt-[env(safe-area-inset-top)]">
                    <div className="flex items-center justify-between h-16 px-4 md:px-8">
                        {/* Mobile menu */}
                        <Sheet open={mobileOpen} onOpenChange={setMobileOpen}>
                            <SheetTrigger asChild className="md:hidden">
                                <Button variant="ghost" size="icon" data-testid="mobile-menu-btn">
                                    <Menu className="w-5 h-5" />
                                </Button>
                            </SheetTrigger>
                            <SheetContent side="left" className="w-72 p-0">
                                <div className="flex flex-col h-full pt-6">
                                    <div className="flex items-center justify-center px-4 mb-6">
                                        <img 
                                            src={LOGO_URL} 
                                            alt="Polarizados Manager" 
                                            className="h-14 w-auto object-contain"
                                        />
                                    </div>
                                    <nav className="flex-1 px-3 space-y-1 overflow-y-auto">
                                        {filteredNavItems.map(item => (
                                            <NavLink key={item.path} item={item} mobile />
                                        ))}
                                    </nav>
                                    <div className="px-3 pt-2 pb-[calc(1rem+env(safe-area-inset-bottom))]">
                                        {UserCard({ onPick: () => setMobileOpen(false) })}
                                    </div>
                                </div>
                            </SheetContent>
                        </Sheet>

                        {/* Mobile logo */}
                        <img 
                            src={LOGO_URL} 
                            alt="Polarizados Manager" 
                            className="h-10 w-auto object-contain md:hidden"
                        />

                        <Button variant="ghost" size="icon" className="hidden md:inline-flex" onClick={toggleSidebar}
                            title={collapsed ? 'Mostrar el menú' : 'Esconder el menú'} aria-label={collapsed ? 'Mostrar el menú' : 'Esconder el menú'}
                            data-testid="sidebar-toggle">
                            {collapsed ? <PanelLeftOpen className="w-5 h-5" /> : <PanelLeftClose className="w-5 h-5" />}
                        </Button>

                        {/* Actions */}
                        <div className="flex items-center gap-2">
                            {/* Theme toggle */}
                            <Button
                                variant="ghost"
                                size="icon"
                                onClick={toggleTheme}
                                data-testid="theme-toggle-btn"
                            >
                                {theme === 'dark' ? (
                                    <Sun className="w-5 h-5" />
                                ) : (
                                    <Moon className="w-5 h-5" />
                                )}
                            </Button>

                            {/* Notifications */}
                            <Button
                                variant="ghost"
                                size="icon"
                                className="relative"
                                onClick={() => navigate('/notifications')}
                                data-testid="notifications-btn"
                            >
                                <Bell className="w-5 h-5" />
                                {unreadCount > 0 && (
                                    <Badge 
                                        className="absolute -top-1 -right-1 h-5 w-5 flex items-center justify-center p-0 text-xs bg-destructive"
                                    >
                                        {unreadCount}
                                    </Badge>
                                )}
                            </Button>

                            {/* User menu */}
                            <DropdownMenu>
                                <DropdownMenuTrigger asChild>
                                    <Button variant="ghost" size="icon" data-testid="user-menu-btn">
                                        <User className="w-5 h-5" />
                                    </Button>
                                </DropdownMenuTrigger>
                                <DropdownMenuContent align="end" className="w-60">
                                    {AccountItems()}
                                </DropdownMenuContent>
                            </DropdownMenu>
                        </div>
                    </div>
                </header>

                {/* Page content */}
                {/* En celular deja espacio para la barra de abajo, así los últimos botones no quedan tapados */}
                <main className="p-3 sm:p-4 md:p-8 pb-[calc(5.5rem+env(safe-area-inset-bottom))] md:pb-8 animate-fade-in">
                    {children}
                </main>
            </div>

            {/* Técnicos en celular: deben instalar la app la primera vez */}
            <InstallAppGate user={user} onLogout={handleLogout} />
            <ChangePinDialog open={pinOpen} onOpenChange={setPinOpen} />
            <ChangePasswordDialog open={pwOpen} onOpenChange={setPwOpen} />
            <ForcePasswordChange />

            {/* Mobile bottom navigation */}
            <nav className="mobile-nav">
                <div className="flex justify-around items-center h-16">
                    {filteredNavItems.filter(item => !item.header).slice(0, 5).map(item => {
                        const Icon = item.icon;
                        const isActive = location.pathname === item.path;
                        return (
                            <Link
                                key={item.path}
                                to={item.path}
                                className={cn(
                                    "flex flex-col items-center justify-center gap-1 px-3 py-2 rounded-lg transition-colors touch-target",
                                    isActive ? "text-primary" : "text-muted-foreground"
                                )}
                                data-testid={`mobile-nav-${item.path.slice(1)}`}
                            >
                                <Icon className="w-5 h-5" />
                                <span className="text-[10px] font-medium">{item.short || item.label.split(' ')[0]}</span>
                            </Link>
                        );
                    })}
                </div>
            </nav>
        </div>
    );
};

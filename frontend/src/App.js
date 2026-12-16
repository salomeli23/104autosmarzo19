import React from 'react';
import { BrowserRouter, Routes, Route, Navigate } from 'react-router-dom';
import { Toaster } from './components/ui/sonner';
import { AuthProvider, useAuth } from './context/AuthContext';
import { ThemeProvider } from './context/ThemeContext';
import { Layout } from './components/Layout';
import { Login } from './pages/Login';
import { Dashboard } from './pages/Dashboard';
import { Appointments } from './pages/Appointments';
import { CheckIn } from './pages/CheckIn';
import { PriorizarCheckin } from './pages/PriorizarCheckin';
import { RegistroFotoVehiculo } from './pages/RegistroFotoVehiculo';
import { BibliotecaAutos } from './pages/BibliotecaAutos';
import { Vehicles } from './pages/Vehicles';
import { Inspections } from './pages/Inspections';
import { Assign } from './pages/Assign';
import { TechnicianView } from './pages/TechnicianView';
import { Billing } from './pages/Billing';
import { Quotes } from './pages/Quotes';
import { ServiceOrders } from './pages/ServiceOrders';
import { Notifications } from './pages/Notifications';
import { Settings } from './pages/Settings';
import CuttingView from './pages/CuttingView';
import { Inventory } from './pages/Inventory';
import { Postventa } from './pages/Postventa';
import { AutoAsignar } from './pages/AutoAsignar';
import { Pagos } from './pages/Pagos';
import { FacturacionElectronica } from './pages/FacturacionElectronica';
import { AutosSalida } from './pages/AutosSalida';
import { Accesorios } from './pages/Accesorios';
import { Calidad } from './pages/Calidad';
import { Liquidaciones } from './pages/Liquidaciones';
import { Retenciones } from './pages/Retenciones';
import { MisComisiones } from './pages/MisComisiones';
import { MisPagos } from './pages/MisPagos';
import { AprobacionCortes } from './pages/AprobacionCortes';
import { Priorizar } from './pages/Priorizar';
import { Reportes } from './pages/Reportes';
import { Comprobantes } from './pages/Comprobantes';
import { Consolidacion } from './pages/Consolidacion';
import { CoordinadorInicio } from './pages/CoordinadorInicio';
import { ConnectionBanner } from './components/ConnectionBanner';
import { SessionPinGate } from './components/SessionPinGate';
import { installFriendlyLoadErrors } from './lib/friendlyErrors';

import { AlertasRollos } from './pages/AlertasRollos';
import { homeFor, roleAllowed } from './lib/utils';
import './App.css';

// Avisos amables cuando una pantalla no puede cargar sus datos
installFriendlyLoadErrors();

const ProtectedRoute = ({ children, allowedRoles, excludeRoles, adminOnly = false }) => {
    const { user, loading, isAuthenticated } = useAuth();

    if (loading) {
        return (
            <div className="min-h-screen flex items-center justify-center bg-background">
                <div className="animate-spin rounded-full h-12 w-12 border-b-2 border-primary"></div>
            </div>
        );
    }

    if (!isAuthenticated) {
        return <Navigate to="/login" replace />;
    }

    // Toda sesión confirma el PIN personal (o lo crea) antes de usar la app
    if (user?.must_change_password || user?.pin_required || user?.pin_setup_required) {
        return <SessionPinGate />;
    }

    if ((allowedRoles && !roleAllowed(user?.role, allowedRoles, adminOnly)) || excludeRoles?.includes(user?.role)) {
        return <Navigate to={homeFor(user?.role)} replace />;
    }

    return <Layout>{children}</Layout>;
};

const PublicRoute = ({ children }) => {
    const { isAuthenticated, loading, user } = useAuth();

    if (loading) {
        return (
            <div className="min-h-screen flex items-center justify-center bg-background">
                <div className="animate-spin rounded-full h-12 w-12 border-b-2 border-primary"></div>
            </div>
        );
    }

    if (isAuthenticated) {
        return <Navigate to={homeFor(user?.role)} replace />;
    }

    return children;
};

function AppRoutes() {
    return (
        <Routes>
            <Route 
                path="/login" 
                element={
                    <PublicRoute>
                        <Login />
                    </PublicRoute>
                } 
            />
            <Route 
                path="/dashboard" 
                element={
                    <ProtectedRoute excludeRoles={['asesor', 'gerencia', 'coordinador', 'calidad']}>
                        <Dashboard />
                    </ProtectedRoute>
                } 
            />
            <Route 
                path="/appointments" 
                element={
                    <ProtectedRoute allowedRoles={['admin', 'asesor', 'coordinador']}>
                        <Appointments />
                    </ProtectedRoute>
                } 
            />
            <Route
                path="/biblioteca"
                element={
                    <ProtectedRoute allowedRoles={['calidad']}>
                        <BibliotecaAutos />
                    </ProtectedRoute>
                }
            />
            <Route
                path="/registro-foto"
                element={
                    <ProtectedRoute allowedRoles={['calidad']}>
                        <RegistroFotoVehiculo />
                    </ProtectedRoute>
                }
            />
            <Route
                path="/priorizar-checkin"
                element={
                    <ProtectedRoute allowedRoles={['admin', 'coordinador']}>
                        <PriorizarCheckin />
                    </ProtectedRoute>
                }
            />
            <Route 
                path="/checkin" 
                element={
                    <ProtectedRoute allowedRoles={['admin', 'asesor', 'coordinador', 'calidad']}>
                        <CheckIn />
                    </ProtectedRoute>
                } 
            />
            <Route 
                path="/vehicles" 
                element={
                    <ProtectedRoute excludeRoles={['asesor']}>
                        <Vehicles />
                    </ProtectedRoute>
                } 
            />
            <Route 
                path="/inspections" 
                element={
                    <ProtectedRoute>
                        <Inspections />
                    </ProtectedRoute>
                } 
            />
            <Route 
                path="/assign" 
                element={
                    <ProtectedRoute allowedRoles={['admin', 'coordinador']}>
                        <Assign />
                    </ProtectedRoute>
                } 
            />
            <Route 
                path="/cutting" 
                element={
                    <ProtectedRoute allowedRoles={['admin', 'corte', 'coordinador']}>
                        <CuttingView />
                    </ProtectedRoute>
                } 
            />
            <Route 
                path="/technician" 
                element={
                    <ProtectedRoute allowedRoles={['admin', 'tecnico']}>
                        <TechnicianView />
                    </ProtectedRoute>
                } 
            />
            <Route 
                path="/billing" 
                element={
                    <ProtectedRoute allowedRoles={['admin', 'facturacion']}>
                        <Billing />
                    </ProtectedRoute>
                } 
            />
            <Route 
                path="/quotes" 
                element={
                    <ProtectedRoute allowedRoles={['admin']}>
                        <Quotes />
                    </ProtectedRoute>
                } 
            />
            <Route 
                path="/service-orders" 
                element={
                    <ProtectedRoute excludeRoles={['asesor']}>
                        <ServiceOrders />
                    </ProtectedRoute>
                } 
            />
            <Route 
                path="/notifications" 
                element={
                    <ProtectedRoute>
                        <Notifications />
                    </ProtectedRoute>
                } 
            />
            <Route 
                path="/settings" 
                element={
                    <ProtectedRoute allowedRoles={['admin']} adminOnly>
                        <Settings />
                    </ProtectedRoute>
                } 
            />
            <Route 
                path="/inventory" 
                element={
                    <ProtectedRoute allowedRoles={['admin', 'coordinador', 'corte']}>
                        <Inventory />
                    </ProtectedRoute>
                } 
            />
            <Route 
                path="/accesorios" 
                element={
                    <ProtectedRoute allowedRoles={['admin', 'accesorios', 'coordinador']}>
                        <Accesorios />
                    </ProtectedRoute>
                } 
            />
            <Route 
                path="/postventa" 
                element={
                    <ProtectedRoute allowedRoles={['admin', 'coordinador']}>
                        <Postventa />
                    </ProtectedRoute>
                } 
            />
            <Route 
                path="/auto-asignar" 
                element={
                    <ProtectedRoute allowedRoles={['admin', 'coordinador']}>
                        <AutoAsignar />
                    </ProtectedRoute>
                } 
            />
            <Route 
                path="/pagos" 
                element={
                    <ProtectedRoute allowedRoles={['admin', 'facturacion', 'coordinador']}>
                        <Pagos />
                    </ProtectedRoute>
                } 
            />
            <Route 
                path="/cutting/alertas" 
                element={
                    <ProtectedRoute allowedRoles={['admin', 'corte', 'coordinador']}>
                        <AlertasRollos />
                    </ProtectedRoute>
                } 
            />
            <Route 
                path="/inicio-coordinador" 
                element={
                    <ProtectedRoute allowedRoles={['coordinador', 'admin']}>
                        <CoordinadorInicio />
                    </ProtectedRoute>
                } 
            />
            <Route 
                path="/consolidacion" 
                element={
                    <ProtectedRoute allowedRoles={['admin', 'gerencia']}>
                        <Consolidacion />
                    </ProtectedRoute>
                } 
            />
            <Route 
                path="/pagos/comprobantes" 
                element={
                    <ProtectedRoute allowedRoles={['admin', 'gerencia']}>
                        <Comprobantes />
                    </ProtectedRoute>
                } 
            />
            <Route 
                path="/facturacion-electronica" 
                element={
                    <ProtectedRoute allowedRoles={['admin', 'facturacion', 'coordinador']}>
                        <FacturacionElectronica />
                    </ProtectedRoute>
                } 
            />
            <Route 
                path="/reportes" 
                element={
                    <ProtectedRoute allowedRoles={['admin', 'liquidaciones', 'facturacion', 'coordinador', 'gerencia']}>
                        <Reportes />
                    </ProtectedRoute>
                } 
            />
            <Route 
                path="/mis-comisiones" 
                element={
                    <ProtectedRoute allowedRoles={['asesor', 'admin']}>
                        <MisComisiones />
                    </ProtectedRoute>
                } 
            />
            <Route 
                path="/aprobacion-cortes" 
                element={
                    <ProtectedRoute allowedRoles={['admin', 'coordinador']}>
                        <AprobacionCortes />
                    </ProtectedRoute>
                } 
            />
            <Route 
                path="/priorizar" 
                element={
                    <ProtectedRoute allowedRoles={['admin', 'coordinador']}>
                        <Priorizar />
                    </ProtectedRoute>
                } 
            />
            <Route 
                path="/mis-pagos" 
                element={
                    <ProtectedRoute allowedRoles={['tecnico', 'admin']}>
                        <MisPagos />
                    </ProtectedRoute>
                } 
            />
            <Route 
                path="/retenciones" 
                element={
                    <ProtectedRoute allowedRoles={['admin', 'facturacion', 'coordinador']}>
                        <Retenciones />
                    </ProtectedRoute>
                } 
            />
            <Route 
                path="/autos-salida" 
                element={
                    <ProtectedRoute allowedRoles={['admin', 'facturacion', 'coordinador', 'seguridad']}>
                        <AutosSalida />
                    </ProtectedRoute>
                } 
            />
            <Route 
                path="/calidad" 
                element={
                    <ProtectedRoute allowedRoles={['admin', 'calidad', 'coordinador']}>
                        <Calidad />
                    </ProtectedRoute>
                } 
            />
            <Route 
                path="/liquidaciones" 
                element={
                    <ProtectedRoute allowedRoles={['admin', 'liquidaciones']}>
                        <Liquidaciones />
                    </ProtectedRoute>
                } 
            />
            {/* Enlace corto del SMS de acceso: abre el ingreso de técnicos con PIN */}
            <Route path="/t" element={<Navigate to="/login?pin=1" replace />} />
            <Route path="/" element={<Navigate to="/dashboard" replace />} />
            <Route path="*" element={<Navigate to="/dashboard" replace />} />
        </Routes>
    );
}

function App() {
    return (
        <ThemeProvider>
            <AuthProvider>
                <BrowserRouter>
                    <AppRoutes />
                    <Toaster position="top-right" richColors />
                    <ConnectionBanner />
                </BrowserRouter>
            </AuthProvider>
        </ThemeProvider>
    );
}

export default App;

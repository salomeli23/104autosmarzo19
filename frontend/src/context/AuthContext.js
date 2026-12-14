import React, { createContext, useContext, useState, useEffect } from 'react';
import { authAPI } from '../lib/api';

const AuthContext = createContext(null);

export const useAuth = () => {
    const context = useContext(AuthContext);
    if (!context) {
        throw new Error('useAuth must be used within an AuthProvider');
    }
    return context;
};

export const AuthProvider = ({ children }) => {
    const [user, setUser] = useState(null);
    const [loading, setLoading] = useState(true);

    useEffect(() => {
        const initAuth = async () => {
            const token = localStorage.getItem('token');
            const savedUser = localStorage.getItem('user');
            
            if (token && savedUser) {
                try {
                    const response = await authAPI.me();
                    setUser(response.data);
                    localStorage.setItem('user', JSON.stringify(response.data));
                } catch (error) {
                    localStorage.removeItem('token');
                    localStorage.removeItem('user');
                }
            }
            setLoading(false);
        };

        initAuth();
    }, []);

    const login = async (email, password) => {
        const response = await authAPI.login({ email, password });
        const { access_token, user: userData } = response.data;
        
        localStorage.setItem('token', access_token);
        localStorage.setItem('user', JSON.stringify(userData));
        setUser(userData);
        
        return userData;
    };

    // Ingreso de técnicos con ID de entrada (10 dígitos) y PIN (5 dígitos; el anterior de 4 también entra)
    const loginWithPin = async (entryId, pin) => {
        const response = await authAPI.pinLogin({ entry_id: entryId, pin });
        const { access_token, user: userData } = response.data;

        localStorage.setItem('token', access_token);
        localStorage.setItem('user', JSON.stringify(userData));
        setUser(userData);

        return userData;
    };

    const register = async (data) => {
        const response = await authAPI.register(data);
        const { access_token, user: userData } = response.data;
        
        localStorage.setItem('token', access_token);
        localStorage.setItem('user', JSON.stringify(userData));
        setUser(userData);
        
        return userData;
    };

    // Sesión desbloqueada con el PIN (o recién creado): guarda el nuevo token
    const unlock = (accessToken, userData) => {
        localStorage.setItem('token', accessToken);
        localStorage.setItem('user', JSON.stringify(userData));
        setUser(userData);
    };

    // Si el servidor dice que falta el PIN, se vuelve a leer el usuario para mostrar la pantalla del PIN
    useEffect(() => {
        const onPinRequired = () => {
            authAPI.me().then(res => {
                setUser(res.data);
                localStorage.setItem('user', JSON.stringify(res.data));
            }).catch(() => {});
        };
        window.addEventListener('pin-required', onPinRequired);
        return () => window.removeEventListener('pin-required', onPinRequired);
    }, []);

    // Vuelve a leer el usuario (por ejemplo, después de crear su PIN)
    const refreshUser = async () => {
        const response = await authAPI.me();
        setUser(response.data);
        localStorage.setItem('user', JSON.stringify(response.data));
        return response.data;
    };

    const logout = () => {
        localStorage.removeItem('token');
        localStorage.removeItem('user');
        setUser(null);
    };

    const value = {
        user,
        loading,
        login,
        loginWithPin,
        register,
        refreshUser,
        unlock,
        logout,
        isAuthenticated: !!user,
        // El administrador operativo usa las mismas funciones del día a día (no Configuración)
        isAdmin: ['admin', 'subadmin'].includes(user?.role),
        isMainAdmin: user?.role === 'admin',
        isAsesor: user?.role === 'asesor',
        isTecnico: user?.role === 'tecnico',
    };

    return (
        <AuthContext.Provider value={value}>
            {children}
        </AuthContext.Provider>
    );
};

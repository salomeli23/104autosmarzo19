import { toast } from 'sonner';

// "Error al cargar las citas", "Error cargando datos", "No se pudieron cargar los reportes"…
const LOAD_ERROR = /^\s*(?:error\s+(?:al\s+)?cargando|error\s+al\s+cargar|no\s+se\s+pud(?:o|ieron)\s+cargar)\s+(.*?)[.\s]*$/i;

const what = (rest) => {
    const r = (rest || '').trim();
    if (!r || /^(los\s+)?datos$/i.test(r)) return 'la información';
    return r;
};

/**
 * Los avisos de "error cargando…" pasan a uno amable: qué no cargó, por qué puede ser (sin internet o señal débil)
 * y un botón Reintentar. Si la misma pantalla falla varias veces, se muestra un solo aviso.
 */
export const installFriendlyLoadErrors = () => {
    if (toast.__friendly) return;
    const original = toast.error.bind(toast);
    toast.error = (message, options) => {
        const m = typeof message === 'string' ? message.match(LOAD_ERROR) : null;
        if (!m) return original(message, options);
        const offline = navigator.onLine === false;
        const thing = what(m[1]);
        return toast.warning(`No pudimos cargar ${thing}`, {
            id: `load-error-${thing}`,
            duration: 9000,
            description: offline
                ? 'Estás sin internet. Cuando vuelva la señal, toca Reintentar.'
                : 'Puede ser la señal o que el servidor tardó en responder. Toca Reintentar en un momento.',
            action: { label: 'Reintentar', onClick: () => window.location.reload() },
        });
    };
    toast.__friendly = true;
};

export default installFriendlyLoadErrors;

import React, { useState, useEffect, useCallback, useRef } from 'react';
import { useNavigate } from 'react-router-dom';
import { ordersAPI, servicesAPI, slotsAPI, notificationsAPI, paymentsAPI, discountCodesAPI, callbellAPI } from '../lib/api';
import { Card, CardContent, CardHeader, CardTitle } from '../components/ui/card';
import { Button } from '../components/ui/button';
import { Input } from '../components/ui/input';
import { Label } from '../components/ui/label';
import { Textarea } from '../components/ui/textarea';
import { Calendar } from '../components/ui/calendar';
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogDescription, DialogTrigger } from '../components/ui/dialog';
import { Checkbox } from '../components/ui/checkbox';
import { Accordion, AccordionContent, AccordionItem, AccordionTrigger } from '../components/ui/accordion';
import { OrderStatusBadge } from '../components/OrderStatusBadge';
import { ServiceBadge } from '../components/ServiceBadge';
import { QRDisplay } from '../components/QRDisplay';
import { PlateBadge } from '../components/PlateBadge';
import { ItemDiscountInput, itemDiscountAmount, itemDiscountFields } from '../components/ItemDiscountInput';
import { RemovalCostInput } from '../components/RemovalCostInput';
import { ServiceInfoButton } from '../components/ServiceInfoButton';
import { CallbellLeadsPanel, payLabel } from '../components/CallbellLeadsPanel';
import { allowsRemoval, removalAmount, withRemovalExtra, REMOVAL_LABEL } from '../lib/removal';
import { CarAvatar } from '../components/CarAvatar';
import { PlateInput } from '../components/PlateInput';
import { PostventaServicesTable, newPostventaRow } from '../components/PostventaServicesTable';
import { AppointmentConfirmDialog } from '../components/AppointmentConfirmDialog';
import { CAR_BRANDS, CAR_MODELS, formatCurrency, isHoliday, COLOMBIA_HOLIDAYS } from '../lib/utils';
import { toast } from 'sonner';
import { Plus, Calendar as CalendarIcon, Clock, User, Car, DollarSign, QrCode, CheckCircle, ArrowRight, AlertCircle, Users, Package, Trash2, PlusCircle, MessageCircle, Mail, Send, UserCog, CalendarClock, Lock, Loader2, ClipboardPaste } from 'lucide-react';
import { format } from 'date-fns';
import { es } from 'date-fns/locale';
import { PostventaBadge } from '../components/PostventaBadge';
import { CheckinByTag } from '../components/CheckinByTag';
import { UpdateOrderButton } from '../components/UpdateOrderButton';
import { ServiceCatalogLabel } from '../components/ServiceCatalogLabel';
import { UltrasecureFilmPicker, SuggestedPriceHint } from '../components/UltrasecureFilmPicker';
import { SunroofAddon, SUNROOF_CATEGORIES } from '../components/SunroofAddon';
import { AccessoryGroups, applyAccessoryGroup } from '../components/AccessoryGroups';
import { PpfPartsPicker, ppfZonesFor, ppfPartsDescription } from '../components/PpfPartsPicker';
import { findCatalogService, defaultServicePrice, serviceDescription } from '../lib/servicePricing';
import { AppointmentNotifications } from '../components/AppointmentNotifications';

const APPOINTMENT_TYPE_LABELS = { franja: 'Por franja', prioridad: 'Por prioridad', postventa: 'Postventa' };

export const Appointments = () => {
    const navigate = useNavigate();
    const [orders, setOrders] = useState([]);
    const [loading, setLoading] = useState(true);
    const [selectedDate, setSelectedDate] = useState(new Date());
    const [dialogOpen, setDialogOpen] = useState(false);
    const [leaveAsk, setLeaveAsk] = useState(false); // ¿salir de una cita sin terminar?
    // Lead de Callbell que se está agendando a mano (le faltaban datos)
    const [callbellLead, setCallbellLead] = useState(null);
    const [callbellRefresh, setCallbellRefresh] = useState(0);
    const [serviceCatalog, setServiceCatalog] = useState({});
    const [createdOrder, setCreatedOrder] = useState(null);
    const [showQRDialog, setShowQRDialog] = useState(false);
    const [slotsAvailability, setSlotsAvailability] = useState(null);
    // Cupos de postventa (2 por franja, sábados sin agenda) para el formulario de Nueva Cita
    const [pvAvailability, setPvAvailability] = useState(null);
    const [loadingSlots, setLoadingSlots] = useState(false);
    
    // Notification email (editable in QR dialog)
    const [notificationEmail, setNotificationEmail] = useState('');
    
    // Services with individual prices
    const [selectedServices, setSelectedServices] = useState([]);
    // Sunroof: siempre adicional, nunca dentro de un servicio (valor personalizable)
    const [sunroof, setSunroof] = useState({ enabled: false, price: '' });
    // Servicios de una cita de postventa (tabla editable, el valor puede ser 0)
    const [postventaServices, setPostventaServices] = useState([]);
    
    // Custom service input
    const [customServiceName, setCustomServiceName] = useState('');
    const [customServicePrice, setCustomServicePrice] = useState('');
    
    // Autocomplete states
    const [brandSuggestions, setBrandSuggestions] = useState([]);
    const [modelSuggestions, setModelSuggestions] = useState([]);
    const [showBrandSuggestions, setShowBrandSuggestions] = useState(false);
    const [showModelSuggestions, setShowModelSuggestions] = useState(false);
    const brandInputRef = useRef(null);
    const modelInputRef = useRef(null);
    
    const [formData, setFormData] = useState({
        client_name: '',
        client_phone: '',
        client_email: '',
        client_cedula: '',
        plate: '',
        brand: '',
        model: '',
        time_slot: '',
        notes: '',
        confirmation_pin: '',
        appointment_type: 'franja', // 'franja' | 'prioridad' | 'postventa'
        authorization_code: '',
        priority_reason: '',
        discount_code: '',
        postventa_code: '',
        postventa_motivo: '',
        original_order_id: '',
        sin_placa: false,
    });
    // Pegar datos del cliente (formulario del chat o "Copiar datos del cliente" de un lead)
    const [pasteText, setPasteText] = useState('');
    const [pasting, setPasting] = useState(false);
    const fillFromPaste = async (raw) => {
        const text = (raw ?? pasteText).trim();
        if (!text) { toast.error('Pega primero los datos del cliente'); return; }
        setPasting(true);
        try {
            const { data: f } = await callbellAPI.parseText(text);
            const phone = (f.telefono || '').replace(/[^\d]/g, '').replace(/^57(?=\d{10}$)/, '');
            const plate = (f.placa || '').toUpperCase().replace(/[^A-Z0-9]/g, '');
            const extra = [f.servicio && `Servicio: ${f.servicio_nombre || f.servicio}`, f.valor && `Valor acordado: ${formatCurrency(f.valor)}`,
                f.pago && `Pago: ${payLabel(f.pago)}`, (f.fecha || f.hora) && `Pidió: ${[f.fecha, f.hora].filter(Boolean).join(' ')}`].filter(Boolean).join(' · ');
            setFormData(prev => ({
                ...prev,
                client_name: f.nombre || prev.client_name,
                client_phone: phone || prev.client_phone,
                client_email: f.email || prev.client_email,
                client_cedula: f.cedula || prev.client_cedula,
                plate: plate || prev.plate,
                ...(plate ? { sin_placa: false } : {}),
                brand: f.marca || prev.brand,
                model: f.modelo || prev.model,
                // Otro cliente: las observaciones del anterior se reemplazan; el mismo cliente: se agregan
                notes: !extra || prev.notes.includes(extra) ? prev.notes
                    : (f.nombre && prev.client_name && f.nombre !== prev.client_name) ? extra
                    : [prev.notes, extra].filter(Boolean).join(' · '),
            }));
            if (f.servicio_id && !selectedServices.some(x => x.serviceId === f.servicio_id)) {
                setSelectedServices(prev => [...prev, { serviceId: f.servicio_id, serviceName: f.servicio_nombre || f.servicio, category: f.servicio_categoria || '',
                    price: Number(f.valor) || 0, parts: serviceRequiresParts(f.servicio_id) ? [] : undefined }]);
            }
            const got = [f.nombre && 'nombre', phone && 'celular', f.email && 'correo', plate && 'placa', f.marca && 'vehículo', f.servicio && (f.servicio_id ? 'servicio' : 'servicio (en observaciones)')].filter(Boolean);
            toast.success('Datos del cliente cargados', { description: `Se llenó: ${got.join(', ')}. Revisa y completa lo que falte.` });
            setPasteText('');
        } catch (e) {
            toast.error(e.response?.data?.detail || 'No se pudieron leer los datos');
        } finally {
            setPasting(false);
        }
    };
    // Confirmación final con reloj de 60 s
    const [confirmOpen, setConfirmOpen] = useState(false);
    const [submitting, setSubmitting] = useState(false);
    // Placa o documento ya registrados: { source: 'plate' | 'document', value, data }
    const [existingMatch, setExistingMatch] = useState(null);
    const askedLookupsRef = useRef(new Set());
    // Estado del código de descuento validado
    const [discountApplied, setDiscountApplied] = useState(null); // { code, discount_type, discount_value, discount_amount, new_total }
    const [validatingDiscount, setValidatingDiscount] = useState(false);

    // Fetch service catalog on mount
    useEffect(() => {
        const fetchCatalog = async () => {
            try {
                const response = await servicesAPI.getCatalog();
                setServiceCatalog(response.data);
            } catch (error) {
                console.error('Error fetching catalog:', error);
            }
        };
        fetchCatalog();
    }, []);

    const fetchPvAvailability = useCallback(async (date) => {
        try {
            const { data } = await slotsAPI.getAvailability(format(date, 'yyyy-MM-dd'), 'postventa');
            setPvAvailability(data);
        } catch (e) {
            setPvAvailability(null);
        }
    }, []);

    // Fetch slot availability when date changes
    const fetchSlotsAvailability = useCallback(async (date) => {
        try {
            setLoadingSlots(true);
            const dateStr = format(date, 'yyyy-MM-dd');
            const response = await slotsAPI.getAvailability(dateStr);
            setSlotsAvailability(response.data);
        } catch (error) {
            console.error('Error fetching slots:', error);
            setSlotsAvailability(null);
        } finally {
            setLoadingSlots(false);
        }
    }, []);

    const fetchOrders = useCallback(async (date) => {
        try {
            setLoading(true);
            const dateStr = format(date, 'yyyy-MM-dd');
            const response = await ordersAPI.getAll({ date: dateStr });
            setOrders(response.data);
        } catch (error) {
            console.error('Error fetching orders:', error);
            toast.error('Error al cargar las citas');
        } finally {
            setLoading(false);
        }
    }, []);

    useEffect(() => {
        fetchOrders(selectedDate);
        fetchSlotsAvailability(selectedDate);
    }, [selectedDate, fetchOrders, fetchSlotsAvailability]);

    const isPvForm = formData.appointment_type === 'postventa';
    useEffect(() => {
        if (isPvForm) fetchPvAvailability(selectedDate);
    }, [isPvForm, selectedDate, fetchPvAvailability]);
    // Franjas del formulario: las de postventa tienen su propio cupo
    const formSlots = isPvForm ? pvAvailability : slotsAvailability;

    // Valor bruto de los servicios seleccionados (sin descuentos, sin IVA)
    const calculateGross = () => {
        if (formData.appointment_type === 'postventa') {
            return postventaServices.reduce((sum, row) => sum + (row.no_charge ? 0 : (parseFloat(row.price) || 0)), 0);
        }
        const servicesSum = selectedServices.reduce((sum, svc) => sum + (svc.price || 0) + removalAmount(svc), 0);
        return servicesSum + (sunroof.enabled ? (parseFloat(sunroof.price) || 0) : 0);
    };
    const removalTotal = () => (formData.appointment_type === 'postventa' ? 0
        : selectedServices.reduce((sum, svc) => sum + removalAmount(svc), 0));
    // Valor de un ítem para su descuento: el servicio más su retiro (sin IVA)
    const svcLineBase = (svc) => (svc.price || 0) + removalAmount(svc);
    // Descuentos de cada ítem (antes de IVA)
    const itemsDiscountTotal = () => (formData.appointment_type === 'postventa' ? 0
        : selectedServices.reduce((sum, svc) => sum + itemDiscountAmount(svcLineBase(svc), svc.discount_type, svc.discount_value), 0));
    // Total después de los descuentos por ítem (el código de descuento se aplica sobre este valor)
    const calculateTotal = () => Math.max(calculateGross() - itemsDiscountTotal(), 0);
    const codeDiscountAmount = () => {
        if (!discountApplied) return 0;
        const base = calculateTotal();
        const v = parseFloat(discountApplied.discount_value) || 0;
        const amount = discountApplied.discount_type === 'percentage' ? Math.round(base * v / 100) : Math.round(v);
        return Math.min(amount, base);
    };
    const totalWithDiscounts = () => calculateTotal() - codeDiscountAmount();
    const handleServiceDiscountChange = (serviceId, patch) => {
        setSelectedServices(prev => prev.map(s => s.serviceId === serviceId ? { ...s, ...patch } : s));
    };

    const handleDateSelect = (date) => {
        if (date) {
            if (date.getDay() === 0) {
                toast.error('Los domingos no hay servicio');
                return;
            }
            if (isHoliday(date)) {
                toast.error('Este día es festivo en Colombia');
                return;
            }
            setSelectedDate(date);
            setFormData(prev => ({ ...prev, time_slot: '' }));
        }
    };

    // Autocomplete handlers for brand
    const handleBrandInputChange = (value) => {
        setFormData(prev => ({ ...prev, brand: value, model: '' }));
        if (value.length > 0) {
            const filtered = CAR_BRANDS.filter(brand => 
                brand.toLowerCase().includes(value.toLowerCase())
            );
            setBrandSuggestions(filtered);
            setShowBrandSuggestions(filtered.length > 0);
        } else {
            setBrandSuggestions([]);
            setShowBrandSuggestions(false);
        }
    };

    const handleBrandSelect = (brand) => {
        setFormData(prev => ({ ...prev, brand, model: '' }));
        setShowBrandSuggestions(false);
    };

    // Autocomplete handlers for model
    const handleModelInputChange = (value) => {
        setFormData(prev => ({ ...prev, model: value }));
        const models = CAR_MODELS[formData.brand] || [];
        if (value.length > 0 && models.length > 0) {
            const filtered = models.filter(model => 
                model.toLowerCase().includes(value.toLowerCase())
            );
            setModelSuggestions(filtered);
            setShowModelSuggestions(filtered.length > 0);
        } else if (value.length === 0 && models.length > 0) {
            setModelSuggestions(models);
            setShowModelSuggestions(true);
        } else {
            setModelSuggestions([]);
            setShowModelSuggestions(false);
        }
    };

    const handleModelSelect = (model) => {
        setFormData(prev => ({ ...prev, model }));
        setShowModelSuggestions(false);
    };

    const handleTimeSlotChange = (value) => {
        setFormData(prev => ({ ...prev, time_slot: value }));
    };

    // Servicios que requieren selección de vidrios/partes
    const SERVICES_WITH_PARTS = [
        'nanooptik', 'black_ceramic_autobahn', 'ultraoptik_aswf', 
        'ceramic_i3_autobahn', 'ceramic_i3_plus_autobahn', 'huperoptik'
    ];
    
    // Partes del vehículo disponibles para polarizado
    const VEHICLE_PARTS = [
        { id: 'panoramico', name: 'Panorámico' },
        { id: 'vidrio_copiloto', name: 'Vidrio Copiloto' },
        { id: 'vidrio_piloto', name: 'Vidrio Piloto' },
        { id: 'vidrio_trasero_piloto', name: 'Vidrio Trasero Piloto' },
        { id: 'vidrio_trasero_copiloto', name: 'Vidrio Trasero Copiloto' },
        { id: 'trasero', name: 'Trasero' },
        { id: 'luneta', name: 'Luneta' },
        { id: 'custodias', name: 'Custodias' },
    ];

    // Check if service requires parts selection
    const serviceRequiresParts = (serviceId) => {
        return SERVICES_WITH_PARTS.includes(serviceId);
    };

    // Toggle service selection
    const handleServiceToggle = (serviceId, serviceName, categoryName) => {
        setSelectedServices(prev => {
            const exists = prev.find(s => s.serviceId === serviceId);
            if (exists) {
                return prev.filter(s => s.serviceId !== serviceId);
            } else {
                // Detailing con precio de lista: se precarga (editable)
                const suggested = defaultServicePrice(findCatalogService(serviceCatalog, serviceId).service);
                return [...prev, { 
                    serviceId, 
                    serviceName, 
                    category: categoryName, 
                    price: suggested || 0,
                    parts: serviceRequiresParts(serviceId) ? [] : undefined,
                    // PPF: el plan viene definido por la opción del catálogo
                    ...(serviceId === 'ppf_partes' ? { ppf_scope: 'partes', ppf_parts: [] } : {}),
                    ...(serviceId === 'ppf_full_body' ? { ppf_scope: 'full' } : {}),
                }];
            }
        });
    };

    // Ultrasecure: la película de polarizado define el precio sugerido (editable)
    const handleFilmPick = (serviceId, { film, film_label, price }) => {
        setSelectedServices(prev => prev.map(s => (s.serviceId === serviceId
            ? { ...s, film, film_label, list_price: price, price }
            : s)));
    };

    // Update service price
    const handleServicePriceChange = (serviceId, price) => {
        setSelectedServices(prev => 
            prev.map(s => s.serviceId === serviceId ? { ...s, price: parseFloat(price) || 0 } : s)
        );
    };

    // Toggle vehicle part for a service
    const handlePartToggle = (serviceId, partId) => {
        setSelectedServices(prev => 
            prev.map(s => {
                if (s.serviceId === serviceId) {
                    const currentParts = s.parts || [];
                    const partExists = currentParts.includes(partId);
                    return {
                        ...s,
                        parts: partExists 
                            ? currentParts.filter(p => p !== partId)
                            : [...currentParts, partId]
                    };
                }
                return s;
            })
        );
    };

    // Select ALL parts for a service (Ultrasecure "Completo")
    const handleSelectAllParts = (serviceId) => {
        setSelectedServices(prev =>
            prev.map(s => {
                if (s.serviceId !== serviceId) return s;
                const allIds = VEHICLE_PARTS.map(p => p.id);
                const isAll = (s.parts || []).length === allIds.length;
                return { ...s, parts: isAll ? [] : allIds };
            })
        );
    };

    // Add custom service
    const handleAddCustomService = () => {
        if (!customServiceName.trim()) {
            toast.error('Ingresa el nombre del servicio o producto');
            return;
        }
        if (!customServicePrice || parseFloat(customServicePrice) <= 0) {
            toast.error('Ingresa el valor del servicio o producto');
            return;
        }
        
        const customId = `custom_${Date.now()}`;
        setSelectedServices(prev => [...prev, {
            serviceId: customId,
            serviceName: customServiceName.trim(),
            category: 'Personalizado',
            price: parseFloat(customServicePrice),
            isCustom: true
        }]);
        setCustomServiceName('');
        setCustomServicePrice('');
        toast.success('Servicio agregado');
    };

    // Remove service
    const handleRemoveService = (serviceId) => {
        setSelectedServices(prev => prev.filter(s => s.serviceId !== serviceId));
    };

    // ============================================================
    // REAGENDAR CITA (posponer / adelantar con el PIN de un coordinador o asesor)
    // ============================================================
    const [rescheduleOrder, setRescheduleOrder] = useState(null);
    const [rsDate, setRsDate] = useState(new Date());
    const [rsSlot, setRsSlot] = useState('');
    const [rsPassword, setRsPassword] = useState('');
    const [rsReason, setRsReason] = useState('');
    const [rsLoading, setRsLoading] = useState(false);
    const [rsSlotsAvailability, setRsSlotsAvailability] = useState(null);

    const openReschedule = async (order) => {
        setRescheduleOrder(order);
        setRsDate(order.date ? new Date(order.date + 'T00:00:00') : new Date());
        setRsSlot(order.is_postventa ? '' : (order.time_slot || ''));
        setRsPassword('');
        setRsReason('');
        // Cargar disponibilidad para la fecha actual de la orden
        try {
            const res = await slotsAPI.getAvailability(order.date || format(new Date(), 'yyyy-MM-dd'), order.is_postventa ? 'postventa' : undefined);
            setRsSlotsAvailability(res.data);
        } catch (e) {
            setRsSlotsAvailability(null);
        }
    };

    const closeReschedule = () => setRescheduleOrder(null);

    // NOTIFICAR AL CLIENTE desde la tarjeta de la cita (WhatsApp o correo)
    const [notifyOrder, setNotifyOrder] = useState(null);
    const [notifyEmail, setNotifyEmail] = useState('');
    const [notifySending, setNotifySending] = useState(false);
    const openNotify = (order) => { setNotifyOrder(order); setNotifyEmail(order.client_email || ''); };
    const notifyWhatsApp = async () => {
        // La ventana se abre antes de esperar al servidor para que el navegador no la bloquee
        const win = window.open('', '_blank');
        try {
            const res = await notificationsAPI.send({ order_id: notifyOrder.id, send_whatsapp: true });
            const wa = res.data.results?.whatsapp;
            if (!wa?.success) throw new Error(wa?.error || 'No se pudo generar el mensaje');
            if (win) win.location.href = wa.url; else window.location.href = wa.url;
            toast.success('Abriendo WhatsApp con el mensaje de la cita');
        } catch (error) {
            if (win) win.close();
            toast.error(error.response?.data?.detail || error.message || 'No se pudo abrir WhatsApp');
        }
    };
    const notifyByEmail = async () => {
        const email = notifyEmail.trim();
        if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) { toast.error('Escribe un correo válido'); return; }
        setNotifySending(true);
        try {
            const res = await notificationsAPI.send({ order_id: notifyOrder.id, send_email: true, email });
            const em = res.data.results?.email;
            if (em?.success) { toast.success(`Correo de la cita enviado a ${email}`); setNotifyOrder(null); }
            else toast.error(em?.error || 'No se pudo enviar el correo');
        } catch (error) {
            toast.error(error.response?.data?.detail || 'No se pudo enviar el correo');
        } finally { setNotifySending(false); }
    };

    const handleRsDateChange = async (newDate) => {
        if (!newDate) return;
        setRsDate(newDate);
        setRsSlot('');
        try {
            const res = await slotsAPI.getAvailability(format(newDate, 'yyyy-MM-dd'), rescheduleOrder?.is_postventa ? 'postventa' : undefined);
            setRsSlotsAvailability(res.data);
        } catch (e) {
            setRsSlotsAvailability(null);
        }
    };

    const submitReschedule = async () => {
        if (!rsSlot) {
            toast.error('Selecciona una nueva franja');
            return;
        }
        if (rsPassword.length < 4) {
            toast.error('Escribe el PIN de 5 dígitos del coordinador o del asesor');
            return;
        }
        setRsLoading(true);
        try {
            const res = await paymentsAPI.reschedule(rescheduleOrder.id, {
                new_date: format(rsDate, 'yyyy-MM-dd'),
                new_time_slot: rsSlot,
                pin: rsPassword,
                reason: rsReason || null,
            });
            const who = res.data.authorized_by ? ` · Autorizó ${res.data.authorized_by} (${res.data.authorized_role})` : '';
            toast.success(
                `Cita reagendada a ${res.data.new_date} ${res.data.new_time}${who}${res.data.email_sent ? ' · Correo enviado' : ''}`
            );
            closeReschedule();
            fetchOrders(selectedDate);
            fetchSlotsAvailability(selectedDate);
        } catch (e) {
            toast.error(e.response?.data?.detail || 'Error al reagendar');
            setRsPassword('');
        } finally {
            setRsLoading(false);
        }
    };

    // ---- Borrador de la cita: se guarda mientras se digita y se recupera al volver a abrir Nueva Cita ----
    const DRAFT_KEY = 'appointment_draft_v1';
    const isDirty = !!(formData.client_name || formData.plate || formData.client_phone || formData.client_email
        || selectedServices.length || postventaServices.length);
    useEffect(() => {
        if (!dialogOpen || callbellLead || !isDirty) return undefined;
        const t = setTimeout(() => {
            try {
                localStorage.setItem(DRAFT_KEY, JSON.stringify({ formData, selectedServices, sunroof, postventaServices, savedAt: Date.now() }));
            } catch { /* sin almacenamiento */ }
        }, 400);
        return () => clearTimeout(t);
    }, [dialogOpen, callbellLead, isDirty, formData, selectedServices, sunroof, postventaServices]);
    // Cerrar la pestaña o recargar con una cita a medias: el navegador pregunta
    useEffect(() => {
        if (!dialogOpen || !isDirty) return undefined;
        const warn = (e) => { e.preventDefault(); e.returnValue = ''; };
        window.addEventListener('beforeunload', warn);
        return () => window.removeEventListener('beforeunload', warn);
    }, [dialogOpen, isDirty]);
    const clearDraft = () => { try { localStorage.removeItem(DRAFT_KEY); } catch { /* sin almacenamiento */ } };
    const restoreDraft = () => {
        let d = null;
        try { d = JSON.parse(localStorage.getItem(DRAFT_KEY) || 'null'); } catch { d = null; }
        if (!d || !d.formData) return;
        setFormData(prev => ({ ...prev, ...d.formData, confirmation_pin: '', authorization_code: '', postventa_code: '' }));
        setSelectedServices(d.selectedServices || []);
        setSunroof(d.sunroof || { enabled: false, price: '' });
        setPostventaServices(d.postventaServices || []);
        toast.message('Recuperamos la cita que estabas agendando', {
            description: d.formData.client_name || d.formData.plate || 'Sigue donde quedaste',
            action: { label: 'Empezar de cero', onClick: () => { clearDraft(); resetForm(); } },
        });
    };
    // Abrir y cerrar la ventana de Nueva Cita: al cerrar con datos digitados se pregunta
    const handleDialogChange = (open) => {
        if (open) {
            setDialogOpen(true);
            if (!callbellLead && !isDirty) restoreDraft();
            return;
        }
        if (isDirty && !callbellLead) { setLeaveAsk(true); return; }
        setDialogOpen(false);
        setCallbellLead(null);
    };
    const leaveKeepingDraft = () => {
        setLeaveAsk(false);
        setDialogOpen(false);
        toast.success('Guardamos lo que llevabas. Toca Nueva Cita para seguir donde quedaste');
    };
    const leaveDiscarding = () => {
        setLeaveAsk(false);
        clearDraft();
        resetForm();
        setDialogOpen(false);
    };

    const resetForm = () => {
        setFormData({
            client_name: '',
            client_phone: '',
            client_email: '',
            client_cedula: '',
            plate: '',
            brand: '',
            model: '',
            time_slot: '',
            notes: '',
            confirmation_pin: '',
            appointment_type: 'franja',
            authorization_code: '',
            priority_reason: '',
            discount_code: '',
            postventa_code: '',
            postventa_motivo: '',
            original_order_id: '',
            sin_placa: false,
        });
        askedLookupsRef.current = new Set();
        setExistingMatch(null);
        setSelectedServices([]);
        setSunroof({ enabled: false, price: '' });
        setPostventaServices([]);
        setCustomServiceName('');
        setCustomServicePrice('');
        setBrandSuggestions([]);
        setModelSuggestions([]);
        setDiscountApplied(null);
    };

    // Validar código de descuento sobre el subtotal actual
    const handleValidateDiscount = async () => {
        const code = (formData.discount_code || '').trim();
        if (!code) {
            toast.error('Ingresa un código de descuento');
            return;
        }
        const subtotal = calculateTotal();
        if (subtotal <= 0) {
            toast.error('Agrega al menos un servicio antes de validar el código');
            return;
        }
        setValidatingDiscount(true);
        try {
            const res = await discountCodesAPI.validate(code, subtotal);
            setDiscountApplied(res.data);
            toast.success(`Código ${res.data.code} aplicado: -${formatCurrency(res.data.discount_amount)}`);
        } catch (e) {
            setDiscountApplied(null);
            toast.error(e.response?.data?.detail || 'Código inválido');
        } finally {
            setValidatingDiscount(false);
        }
    };

    const handleRemoveDiscount = () => {
        setDiscountApplied(null);
        setFormData(prev => ({ ...prev, discount_code: '' }));
    };

    // Detecta si la placa o el documento ya tienen órdenes registradas
    const checkExisting = useCallback(async (source, value) => {
        const key = `${source}:${value}`;
        if (askedLookupsRef.current.has(key)) return;
        askedLookupsRef.current.add(key);
        try {
            const res = await ordersAPI.lookupExisting(source === 'plate' ? { plate: value } : { document: value });
            const data = res.data?.[source];
            if (data) setExistingMatch({ source, value, data });
        } catch (error) {
            askedLookupsRef.current.delete(key);
            console.error('Error looking up existing client:', error);
        }
    }, []);

    useEffect(() => {
        if (!dialogOpen || formData.sin_placa || formData.plate.length !== 6) return;
        checkExisting('plate', formData.plate);
    }, [dialogOpen, formData.plate, checkExisting]);

    useEffect(() => {
        const doc = formData.client_cedula.trim();
        if (!dialogOpen || doc.length < 5) return undefined;
        const timer = setTimeout(() => checkExisting('document', doc), 700);
        return () => clearTimeout(timer);
    }, [dialogOpen, formData.client_cedula, checkExisting]);

    const applyExistingMatch = (asPostventa) => {
        if (!existingMatch) return;
        const cd = existingMatch.data.client_data || {};
        // Evita volver a preguntar por el mismo cliente al llenar el otro campo
        if (cd.plate) askedLookupsRef.current.add(`plate:${cd.plate}`);
        if (cd.client_cedula) askedLookupsRef.current.add(`document:${cd.client_cedula}`);
        setFormData(prev => ({
            ...prev,
            client_name: prev.client_name || cd.client_name || '',
            client_phone: prev.client_phone || cd.client_phone || '',
            client_email: prev.client_email || cd.client_email || '',
            client_cedula: prev.client_cedula || cd.client_cedula || '',
            ...(existingMatch.source === 'plate'
                ? { brand: prev.brand || cd.brand || '', model: prev.model || cd.model || '' }
                : {}),
            ...(asPostventa
                ? { appointment_type: 'postventa', original_order_id: existingMatch.data.last_order?.id || '' }
                : {}),
        }));
        setExistingMatch(null);
    };

    // Al elegir Postventa la tabla arranca con una fila lista para llenar
    useEffect(() => {
        if (formData.appointment_type === 'postventa' && postventaServices.length === 0) {
            setPostventaServices([newPostventaRow()]);
        }
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [formData.appointment_type]);

    const buildServicesData = () => {
        if (formData.appointment_type === 'postventa') {
            const catalogServices = Object.values(serviceCatalog).flatMap(cat => cat.services || []);
            const rows = postventaServices.filter(row => row.name.trim());
            if (rows.length === 0) {
                return [{ service: 'postventa', description: `Postventa - ${formData.postventa_motivo.trim()}`, price: 0 }];
            }
            return rows.map(row => {
                const name = row.name.trim();
                const match = catalogServices.find(s => s.name.toLowerCase() === name.toLowerCase());
                return {
                    service: match ? match.id : 'postventa',
                    description: `Postventa - ${name}`,
                    price: row.no_charge ? 0 : (parseFloat(row.price) || 0),
                    no_charge: !!row.no_charge,
                };
            });
        }
        const servicesData = selectedServices.map(svc => ({
            service: svc.serviceId,
            price: svc.price,
            description: serviceDescription(svc.category, svc.serviceName, svc.film_label),
            parts: svc.parts || [],
            extras: withRemovalExtra([], removalAmount(svc)),
            film: svc.film || null,
            film_label: svc.film_label || null,
            list_price: svc.list_price ?? null,
            ...itemDiscountFields(svc),
            ...(svc.ppf_scope ? {
                ppf_scope: svc.ppf_scope,
                ppf_parts: svc.ppf_scope === 'partes' ? (svc.ppf_parts || []) : [],
                ppf_zones: svc.ppf_scope === 'partes' ? ppfZonesFor(svc.ppf_parts || []) : [],
                ppf_parts_description: svc.ppf_scope === 'partes' ? ppfPartsDescription(svc.ppf_parts || []) : 'Full Body',
            } : {}),
        }));
        // El sunroof va como línea propia (Check-in lo reconoce como adicional)
        if (sunroof.enabled) {
            servicesData.push({
                service: 'sunroof_adicional',
                price: parseFloat(sunroof.price) || 0,
                description: 'Adicional - Sunroof',
                parts: ['sunroof'],
                extras: [],
            });
        }
        if (servicesData.length === 0 && formData.appointment_type === 'postventa') {
            return [{ service: 'postventa', description: `Postventa - ${formData.postventa_motivo.trim()}`, price: 0 }];
        }
        return servicesData;
    };

    // Paso 1: validar y abrir el modal de confirmación
    const handleSubmit = (e) => {
        e.preventDefault();
        const type = formData.appointment_type;
        const isPriority = type === 'prioridad';
        const isPostventa = type === 'postventa';

        if (!formData.sin_placa && formData.plate.length !== 6) {
            toast.error('La placa debe tener 6 caracteres, o marca "Auto nuevo sin placa"');
            return;
        }
        if (!formData.brand.trim() || !formData.model.trim()) {
            toast.error('Ingresa la marca y el modelo del vehículo');
            return;
        }
        const missingFilm = !isPostventa && selectedServices.find(svc => {
            const { service } = findCatalogService(serviceCatalog, svc.serviceId);
            return service?.film_prices && !svc.film;
        });
        if (missingFilm) {
            toast.error(`Elige el polarizado que lleva ${missingFilm.serviceName} (Ultrasecure)`);
            return;
        }
        if (!isPostventa && selectedServices.some(svc => svc.ppf_scope === 'partes' && !(svc.ppf_parts || []).length)) {
            toast.error('Elige las partes del PPF por partes');
            return;
        }

        if (!isPostventa && selectedServices.length === 0) {
            toast.error('Selecciona al menos un servicio');
            return;
        }

        if (!isPriority) {
            if (!formData.time_slot) {
                toast.error('Selecciona una franja horaria');
                return;
            }
            const selectedSlot = formSlots?.slots?.find(s => s.id === formData.time_slot);
            if (selectedSlot && selectedSlot.remaining <= 0) {
                toast.error('Esta franja ya no tiene cupos disponibles');
                return;
            }
        }

        if (!isPostventa && sunroof.enabled && (sunroof.price === '' || !(parseFloat(sunroof.price) >= 0))) {
            toast.error('Ingresa el valor del sunroof adicional');
            return;
        }

        if (!isPostventa && calculateGross() <= 0) {
            toast.error('Ingresa el valor de al menos un servicio');
            return;
        }

        if (isPriority) {
            if (!formData.authorization_code || formData.authorization_code.trim() === '') {
                toast.error('Ingresa el código de autorización para citas por prioridad');
                return;
            }
        } else if (isPostventa) {
            if (postventaServices.some(row => !row.name.trim())) {
                toast.error('Escribe el nombre de cada servicio de postventa o quita la fila vacía');
                return;
            }
            if (postventaServices.some(row => (parseFloat(row.price) || 0) < 0)) {
                toast.error('El valor de los servicios no puede ser negativo');
                return;
            }
            if (!formData.postventa_motivo.trim()) {
                toast.error('Describe el motivo de la postventa');
                return;
            }
            if (!formData.postventa_code.trim()) {
                toast.error('Escribe tu PIN para agendar la postventa');
                return;
            }
        } else if (!formData.confirmation_pin || formData.confirmation_pin.trim() === '') {
            toast.error('Escribe tu PIN para agendar');
            return;
        }

        setConfirmOpen(true);
    };

    // Paso 2: el usuario confirmó dentro de los 60 s
    const createAppointment = async () => {
        const isPriority = formData.appointment_type === 'prioridad';
        const isPostventa = formData.appointment_type === 'postventa';
        const total = calculateGross();
        setSubmitting(true);
        try {
            const submitData = {
                client_name: formData.client_name,
                client_phone: formData.client_phone,
                client_email: formData.client_email || null,
                client_cedula: formData.client_cedula || null,
                plate: formData.sin_placa ? '' : formData.plate,
                sin_placa: !!formData.sin_placa,
                brand: formData.brand,
                model: formData.model,
                year: null,
                color: null,
                date: format(selectedDate, 'yyyy-MM-dd'),
                time_slot: isPriority ? 'prioridad' : formData.time_slot,
                services: buildServicesData(),
                negotiated_value: total,
                notes: formData.notes || (isPostventa ? formData.postventa_motivo.trim() : null),
                confirmation_pin: isPriority || isPostventa ? null : formData.confirmation_pin.trim(),
                is_priority: isPriority,
                authorization_code: isPriority
                    ? formData.authorization_code.trim()
                    : isPostventa ? formData.postventa_code.trim() : null,
                priority_reason: isPriority ? (formData.priority_reason || null) : null,
                discount_code: discountApplied ? discountApplied.code : null,
                callbell_uuid: callbellLead?.uuid || null,
                is_postventa: isPostventa,
                postventa_type: isPostventa ? 'postventa' : null,
                postventa_motivo: isPostventa ? formData.postventa_motivo.trim() : null,
                original_order_id: isPostventa ? (formData.original_order_id || null) : null,
            };

            const response = await ordersAPI.create(submitData);
            setConfirmOpen(false);
            setCreatedOrder(response.data);
            setNotificationEmail(response.data.client_email || ''); // Set email for notification
            setDialogOpen(false);
            setShowQRDialog(true);
            fetchOrders(selectedDate);
            fetchSlotsAvailability(selectedDate);
            if (isPvForm) fetchPvAvailability(selectedDate);
            resetForm();
            clearDraft();
            if (callbellLead) { setCallbellLead(null); setCallbellRefresh(n => n + 1); }
        } catch (error) {
            setConfirmOpen(false);
            toast.error(error.response?.data?.detail || 'Error al agendar cita');
        } finally {
            setSubmitting(false);
        }
    };

    const confirmSections = () => {
        const type = formData.appointment_type;
        const total = totalWithDiscounts();
        return [
            {
                title: 'Cita',
                rows: [
                    { label: 'Tipo', value: APPOINTMENT_TYPE_LABELS[type], highlight: true },
                    { label: 'Fecha', value: format(selectedDate, "EEEE d 'de' MMMM yyyy", { locale: es }) },
                    { label: 'Franja', value: type === 'prioridad' ? 'Prioridad (inmediata)' : getSlotDisplayName(formData.time_slot) },
                    { label: 'Motivo de prioridad', value: type === 'prioridad' ? formData.priority_reason : null },
                    { label: 'Motivo de postventa', value: type === 'postventa' ? formData.postventa_motivo : null },
                    { label: 'Notas', value: formData.notes },
                ],
            },
            {
                title: 'Cliente',
                rows: [
                    { label: 'Nombre', value: formData.client_name },
                    { label: 'Teléfono', value: formData.client_phone },
                    { label: 'Email', value: formData.client_email },
                    { label: 'Cédula/Documento', value: formData.client_cedula },
                ],
            },
            {
                title: 'Vehículo',
                rows: [
                    { label: 'Placa', value: formData.sin_placa ? 'Auto nuevo sin placa (se asigna una provisional)' : <PlateBadge plate={formData.plate} size="md" /> },
                    { label: 'Marca', value: formData.brand },
                    { label: 'Modelo', value: formData.model },
                ],
            },
            {
                title: 'Servicios',
                rows: [
                    ...(type === 'postventa'
                        ? buildServicesData().map(svc => ({ label: svc.description.replace(/^Postventa - /, ''), value: svc.no_charge ? 'Sin pago' : formatCurrency(svc.price) }))
                        : [
                            ...selectedServices.map(svc => {
                                const disc = itemDiscountAmount(svcLineBase(svc), svc.discount_type, svc.discount_value);
                                return { label: svc.film_label ? `${svc.serviceName} · ${svc.film_label}` : svc.serviceName,
                                    value: disc > 0 ? `${formatCurrency(svc.price || 0)} (-${formatCurrency(disc)})` : formatCurrency(svc.price || 0) };
                            }),
                            ...(sunroof.enabled ? [{ label: 'Sunroof (adicional)', value: formatCurrency(parseFloat(sunroof.price) || 0) }] : []),
                            ...(removalTotal() > 0 ? [{ label: REMOVAL_LABEL, value: formatCurrency(removalTotal()) }] : []),
                        ]),
                    { label: 'Descuentos por ítem (antes de IVA)', value: itemsDiscountTotal() > 0 ? `-${formatCurrency(itemsDiscountTotal())}` : null },
                    { label: `Descuento ${discountApplied?.code || ''}`, value: discountApplied ? `-${formatCurrency(codeDiscountAmount())}` : null },
                    { label: 'Total', value: formatCurrency(total), highlight: true },
                ],
            },
        ];
    };

    const handleCloseQRDialog = () => {
        setShowQRDialog(false);
        setCreatedOrder(null);
    };

    const disabledDays = (date) => {
        // Obtener la fecha de hoy sin hora (solo año, mes, día)
        const today = new Date();
        today.setHours(0, 0, 0, 0);
        
        // Crear copia de la fecha para comparar sin hora
        const compareDate = new Date(date);
        compareDate.setHours(0, 0, 0, 0);
        
        // Deshabilitar: fechas pasadas, domingos y festivos de Colombia
        return compareDate < today || date.getDay() === 0 || isHoliday(date);
    };

    // Verificar si una franja horaria está disponible según la hora actual
    const isSlotAvailableByTime = (slot) => {
        const today = new Date();
        const selectedDateStr = format(selectedDate, 'yyyy-MM-dd');
        const todayStr = format(today, 'yyyy-MM-dd');
        
        // Si no es hoy, todas las franjas están disponibles (respetando capacidad)
        if (selectedDateStr !== todayStr) {
            return true;
        }
        
        // Si es hoy, verificar que la franja no haya terminado
        // Obtener hora actual en Colombia (UTC-5)
        const nowUTC = new Date();
        const colombiaOffset = -5; // UTC-5
        const colombiaTime = new Date(nowUTC.getTime() + (colombiaOffset * 60 * 60 * 1000));
        
        const currentHour = colombiaTime.getUTCHours();
        const currentMinute = colombiaTime.getUTCMinutes();
        const currentTimeInMinutes = currentHour * 60 + currentMinute;
        
        // Parsear hora de FIN del slot (formato "HH:MM")
        const [slotEndHour, slotEndMinute] = slot.end.split(':').map(Number);
        const slotEndInMinutes = slotEndHour * 60 + slotEndMinute;
        
        // La franja está disponible si aún no ha terminado (hora actual < hora fin)
        return currentTimeInMinutes < slotEndInMinutes;
    };

    const getSlotDisplayName = (slotId) => {
        const slot = slotsAvailability?.slots?.find(s => s.id === slotId);
        if (slot) {
            return `${slot.name} (${slot.start} - ${slot.end})`;
        }
        return slotId;
    };

    // Defensive slot bucketing: matches legacy time_slot values like "08-12",
    // "8:00 AM - 10:00 AM", "08:00 - 09:00" to the current franja_X ids.
    const slotIdForOrder = (order, slots) => {
        if (!slots || !slots.length) return null;
        if (slots.some(s => s.id === order.time_slot)) return order.time_slot;
        let hour = null;
        if (order.scheduled_time) {
            const [h] = String(order.scheduled_time).split(':');
            hour = parseInt(h, 10);
        } else if (order.time_slot) {
            const m = String(order.time_slot).match(/(\d{1,2})/);
            if (m) hour = parseInt(m[1], 10);
        }
        if (hour == null || Number.isNaN(hour)) return slots[0]?.id || null;
        const mins = hour * 60;
        for (const s of slots) {
            const [sh, sm] = s.start.split(':').map(Number);
            const [eh, em] = s.end.split(':').map(Number);
            const startM = sh * 60 + sm;
            const endM = eh * 60 + em;
            if (mins >= startM && mins < endM) return s.id;
        }
        // Fallback: bucket by closest start
        return slots[0].id;
    };

    const ordersBySlot = slotsAvailability?.slots?.reduce((acc, slot) => {
        acc[slot.id] = orders.filter(o => slotIdForOrder(o, slotsAvailability.slots) === slot.id);
        return acc;
    }, {}) || {};

    return (
        <div className="space-y-6" data-testid="appointments-page">
            {/* QR Dialog */}
            <Dialog open={leaveAsk} onOpenChange={(v) => !v && setLeaveAsk(false)}>
                <DialogContent className="max-w-sm" data-testid="leave-appointment-dialog">
                    <DialogHeader>
                        <DialogTitle>¿Salir sin agendar?</DialogTitle>
                        <DialogDescription>
                            Tienes una cita a medias{formData.client_name ? ` de ${formData.client_name}` : ''}{formData.plate ? ` (${formData.plate})` : ''}. ¿Qué hacemos con lo que digitaste?
                        </DialogDescription>
                    </DialogHeader>
                    <div className="flex flex-col gap-2">
                        <Button onClick={leaveKeepingDraft} data-testid="leave-keep-draft">Guardar y salir</Button>
                        <Button variant="outline" className="border-red-500/40 text-red-400" onClick={leaveDiscarding} data-testid="leave-discard">Descartar y salir</Button>
                        <Button variant="ghost" onClick={() => setLeaveAsk(false)} data-testid="leave-continue">Seguir agendando</Button>
                    </div>
                </DialogContent>
            </Dialog>

            <Dialog open={showQRDialog} onOpenChange={setShowQRDialog}>
                <DialogContent className="max-w-md">
                    <DialogHeader>
                        <DialogTitle className="font-heading text-xl flex items-center gap-2">
                            <CheckCircle className="w-6 h-6 text-green-500" />
                            ¡Cita Agendada!
                        </DialogTitle>
                    </DialogHeader>
                    {createdOrder && (
                        <div className="space-y-4">
                            <div className="p-4 rounded-lg bg-muted/50 space-y-2">
                                <div className="flex items-center gap-2">
                                    <User className="w-4 h-4 text-muted-foreground" />
                                    <span className="font-medium">{createdOrder.client_name}</span>
                                </div>
                                <div className="flex items-center gap-2">
                                    <Car className="w-4 h-4 text-muted-foreground" />
                                    <PlateBadge plate={createdOrder.plate} size="md" />
                                    <span className="text-muted-foreground">
                                        - {createdOrder.brand} {createdOrder.model}
                                    </span>
                                </div>
                                <div className="flex items-center gap-2">
                                    <Clock className="w-4 h-4 text-muted-foreground" />
                                    <span>{createdOrder.date} • {getSlotDisplayName(createdOrder.time_slot)}</span>
                                </div>
                            </div>

                            {/* Hora específica de la cita */}
                            {createdOrder.scheduled_time && (
                                <div className="p-4 rounded-lg bg-gradient-to-r from-cyan-500/20 to-blue-500/20 border border-cyan-500/40 text-center">
                                    <p className="text-sm text-muted-foreground">Hora de su cita:</p>
                                    <p className="text-3xl font-mono font-bold text-cyan-400">
                                        {createdOrder.scheduled_time}
                                    </p>
                                    <p className="text-xs text-muted-foreground mt-1">
                                        El check-in estará disponible a partir de esta hora
                                    </p>
                                </div>
                            )}

                            <QRDisplay 
                                qrCode={createdOrder.qr_code}
                                orderCode={createdOrder.order_code}
                                clientName={createdOrder.client_name}
                            />

                            {/* Notification Buttons */}
                            <div className="p-4 rounded-lg border border-dashed border-muted-foreground/50 space-y-3">
                                <p className="text-sm font-medium flex items-center gap-2">
                                    <Send className="w-4 h-4" />
                                    Enviar confirmación al cliente:
                                </p>
                                
                                {/* Editable Email Field */}
                                <div className="flex gap-2 items-center">
                                    <Mail className="w-4 h-4 text-muted-foreground flex-shrink-0" />
                                    <Input
                                        type="email"
                                        value={notificationEmail}
                                        onChange={(e) => setNotificationEmail(e.target.value)}
                                        placeholder="correo@ejemplo.com"
                                        className="flex-1 h-9 text-sm"
                                        data-testid="notification-email-input"
                                    />
                                </div>
                                
                                <div className="flex gap-2">
                                    <Button
                                        variant="outline"
                                        className="flex-1 bg-green-500/10 border-green-500/30 hover:bg-green-500/20 text-green-500"
                                        onClick={async () => {
                                            try {
                                                const res = await notificationsAPI.getWhatsAppUrl(createdOrder.id);
                                                window.open(res.data.url, '_blank');
                                                toast.success('Abriendo WhatsApp...');
                                            } catch (error) {
                                                toast.error('Error al generar enlace de WhatsApp');
                                            }
                                        }}
                                        data-testid="send-whatsapp-btn"
                                    >
                                        <MessageCircle className="w-4 h-4 mr-2" />
                                        WhatsApp
                                    </Button>
                                    <Button
                                        variant="outline"
                                        className="flex-1 bg-blue-500/10 border-blue-500/30 hover:bg-blue-500/20 text-blue-500"
                                        onClick={async () => {
                                            if (!notificationEmail) {
                                                toast.error('Ingresa un correo electrónico');
                                                return;
                                            }
                                            try {
                                                const res = await notificationsAPI.send({
                                                    order_id: createdOrder.id,
                                                    send_email: true,
                                                    email: notificationEmail
                                                });
                                                if (res.data.results?.email?.success) {
                                                    toast.success(`Correo enviado a ${notificationEmail}`);
                                                } else {
                                                    toast.error(res.data.results?.email?.error || 'Error al enviar correo');
                                                }
                                            } catch (error) {
                                                toast.error('Error al enviar correo electrónico');
                                            }
                                        }}
                                        data-testid="send-email-btn"
                                    >
                                        <Mail className="w-4 h-4 mr-2" />
                                        Email
                                    </Button>
                                </div>
                            </div>

                            <div className="flex gap-2">
                                <Button variant="outline" onClick={handleCloseQRDialog} className="flex-1">
                                    Cerrar
                                </Button>
                                <Button 
                                    onClick={() => {
                                        handleCloseQRDialog();
                                        window.location.href = '/checkin';
                                    }}
                                    className="flex-1 brand-glow"
                                >
                                    Ir a Check-in
                                    <ArrowRight className="w-4 h-4 ml-2" />
                                </Button>
                            </div>
                        </div>
                    )}
                </DialogContent>
            </Dialog>

            {/* Header */}
            <div className="flex flex-col sm:flex-row justify-between items-start sm:items-center gap-4">
                <div>
                    <h1 className="font-heading text-3xl md:text-4xl">Agendamiento</h1>
                    <p className="text-muted-foreground">Gestiona las citas del taller</p>
                </div>
                <Dialog open={dialogOpen} onOpenChange={handleDialogChange}>
                    <DialogTrigger asChild>
                        <Button className="brand-glow touch-target" data-testid="new-appointment-btn">
                            <Plus className="w-4 h-4 mr-2" />
                            Nueva Cita
                        </Button>
                    </DialogTrigger>
                    <DialogContent className="max-w-2xl max-h-[90vh] overflow-y-auto">
                        <DialogHeader>
                            <DialogTitle className="font-heading text-xl">Agendar Nueva Cita</DialogTitle>
                            {callbellLead && (
                                <p className="text-xs text-emerald-400" data-testid="callbell-scheduling-note">
                                    Agendando el lead de Callbell de {callbellLead.name || callbellLead.phone}{callbellLead.problem ? `: ${callbellLead.problem}` : ''}
                                    {(callbellLead.attended_by_name || callbellLead.assigned_name) && ` · Atendió: ${callbellLead.attended_by_name || callbellLead.assigned_name}`}
                                </p>
                            )}
                            <DialogDescription>Complete los datos del cliente, vehículo y servicios</DialogDescription>
                        </DialogHeader>
                        <form onSubmit={handleSubmit} className="space-y-6">
                            {/* Pegar datos del cliente */}
                            <div className="space-y-2 p-3 rounded-lg border border-emerald-500/30 bg-emerald-500/5" data-testid="paste-client-box">
                                <Label className="flex items-center gap-2 text-emerald-400">
                                    <ClipboardPaste className="w-4 h-4" />
                                    Pegar datos del cliente
                                </Label>
                                <p className="text-xs text-muted-foreground">
                                    Pega aquí el formulario del chat o lo copiado con "Copiar datos del cliente": se llenan solos el nombre, celular, correo, placa, vehículo y servicio.
                                </p>
                                <Textarea
                                    value={pasteText}
                                    onChange={(e) => setPasteText(e.target.value)}
                                    onPaste={(e) => {
                                        const t = e.clipboardData?.getData('text');
                                        if (t && t.trim()) { e.preventDefault(); setPasteText(t); fillFromPaste(t); }
                                    }}
                                    placeholder={'Nombre completo: …\nPlaca: …\nCelular: …'}
                                    rows={3}
                                    data-testid="paste-client-input"
                                />
                                <div className="flex justify-end">
                                    <Button type="button" size="sm" variant="secondary" onClick={() => fillFromPaste()} disabled={pasting || !pasteText.trim()} data-testid="paste-client-btn">
                                        {pasting ? <Loader2 className="w-4 h-4 mr-1 animate-spin" /> : <ClipboardPaste className="w-4 h-4 mr-1" />}
                                        Llenar datos
                                    </Button>
                                </div>
                            </div>
                            {/* Tipo de Cita */}
                            <div className="space-y-2 p-3 rounded-lg border border-cyan-500/30 bg-cyan-500/5">
                                <Label className="flex items-center gap-2 text-cyan-400">
                                    <Clock className="w-4 h-4" />
                                    Tipo de Cita *
                                </Label>
                                <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
                                    <button
                                        type="button"
                                        onClick={() => setFormData(prev => ({ ...prev, appointment_type: 'franja' }))}
                                        className={`p-3 rounded-lg border text-left transition-all ${
                                            formData.appointment_type === 'franja'
                                                ? 'border-cyan-500 bg-cyan-500/10'
                                                : 'border-border bg-card hover:border-cyan-500/50'
                                        }`}
                                        data-testid="appointment-type-franja"
                                    >
                                        <p className="font-medium">Por franja</p>
                                        <p className="text-xs text-muted-foreground">Respeta cupos y horarios</p>
                                    </button>
                                    <button
                                        type="button"
                                        onClick={() => setFormData(prev => ({ ...prev, appointment_type: 'prioridad' }))}
                                        className={`p-3 rounded-lg border text-left transition-all ${
                                            formData.appointment_type === 'prioridad'
                                                ? 'border-amber-500 bg-amber-500/10'
                                                : 'border-border bg-card hover:border-amber-500/50'
                                        }`}
                                        data-testid="appointment-type-prioridad"
                                    >
                                        <p className="font-medium">Por prioridad</p>
                                        <p className="text-xs text-muted-foreground">Sin franja · requiere código</p>
                                    </button>
                                    <button
                                        type="button"
                                        onClick={() => setFormData(prev => ({ ...prev, appointment_type: 'postventa' }))}
                                        className={`p-3 rounded-lg border text-left transition-all ${
                                            formData.appointment_type === 'postventa'
                                                ? 'border-emerald-500 bg-emerald-500/10'
                                                : 'border-border bg-card hover:border-emerald-500/50'
                                        }`}
                                        data-testid="appointment-type-postventa"
                                    >
                                        <p className="font-medium">Postventa</p>
                                        <p className="text-xs text-muted-foreground">Cliente existente · requiere contraseña</p>
                                    </button>
                                </div>
                            </div>

                            {/* Client Info */}
                            <div className="space-y-4">
                                <h3 className="font-heading text-lg flex items-center gap-2">
                                    <User className="w-4 h-4" />
                                    Datos del Cliente
                                </h3>
                                <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                                    <div className="space-y-2">
                                        <Label htmlFor="client_name">Nombre *</Label>
                                        <Input
                                            id="client_name"
                                            value={formData.client_name}
                                            onChange={(e) => setFormData(prev => ({ ...prev, client_name: e.target.value }))}
                                            required
                                            data-testid="appointment-client-name"
                                        />
                                    </div>
                                    <div className="space-y-2">
                                        <Label htmlFor="client_phone">Teléfono *</Label>
                                        <Input
                                            id="client_phone"
                                            value={formData.client_phone}
                                            onChange={(e) => setFormData(prev => ({ ...prev, client_phone: e.target.value }))}
                                            required
                                            data-testid="appointment-client-phone"
                                        />
                                    </div>
                                </div>
                                <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                                    <div className="space-y-2">
                                        <Label htmlFor="client_email">Email</Label>
                                        <Input
                                            id="client_email"
                                            type="email"
                                            value={formData.client_email}
                                            onChange={(e) => setFormData(prev => ({ ...prev, client_email: e.target.value }))}
                                            data-testid="appointment-client-email"
                                        />
                                    </div>
                                    <div className="space-y-2">
                                        <Label htmlFor="client_cedula">Cédula/Documento</Label>
                                        <Input
                                            id="client_cedula"
                                            value={formData.client_cedula}
                                            onChange={(e) => setFormData(prev => ({ ...prev, client_cedula: e.target.value }))}
                                            data-testid="appointment-client-cedula"
                                        />
                                    </div>
                                </div>
                            </div>

                            {/* Vehicle Info */}
                            <div className="space-y-4">
                                <h3 className="font-heading text-lg flex items-center gap-2">
                                    <Car className="w-4 h-4" />
                                    Datos del Vehículo
                                </h3>
                                <div className="space-y-2">
                                    <Label>
                                        Placa * <span className="text-xs text-muted-foreground font-normal">(6 caracteres, solo letras y números)</span>
                                    </Label>
                                    {!formData.sin_placa && (
                                        <PlateInput
                                            value={formData.plate}
                                            onChange={(plate) => setFormData(prev => ({ ...prev, plate }))}
                                            testId="appointment-plate"
                                        />
                                    )}
                                    <label className="flex items-center gap-2 text-sm cursor-pointer w-fit" data-testid="sin-placa-check">
                                        <input type="checkbox" className="w-4 h-4 accent-[hsl(var(--primary))]" checked={!!formData.sin_placa}
                                            onChange={(e) => setFormData(prev => ({ ...prev, sin_placa: e.target.checked, plate: e.target.checked ? '' : prev.plate }))} />
                                        Auto nuevo sin placa
                                    </label>
                                    {formData.sin_placa && (
                                        <p className="text-xs text-muted-foreground">Se le asigna una placa provisional (SP0001…). Cuando tenga la placa real, se cambia desde la cita con "Poner placa".</p>
                                    )}
                                </div>
                                <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                                    <div className="space-y-2 relative">
                                        <Label>Marca *</Label>
                                        <Input
                                            ref={brandInputRef}
                                            value={formData.brand}
                                            onChange={(e) => handleBrandInputChange(e.target.value)}
                                            onFocus={() => {
                                                if (formData.brand.length > 0) {
                                                    const filtered = CAR_BRANDS.filter(b => 
                                                        b.toLowerCase().includes(formData.brand.toLowerCase())
                                                    );
                                                    setBrandSuggestions(filtered);
                                                    setShowBrandSuggestions(filtered.length > 0);
                                                }
                                            }}
                                            onBlur={() => setTimeout(() => setShowBrandSuggestions(false), 200)}
                                            placeholder="Escriba la marca..."
                                            data-testid="appointment-brand"
                                            autoComplete="off"
                                        />
                                        {showBrandSuggestions && brandSuggestions.length > 0 && (
                                            <div className="absolute z-50 w-full mt-1 bg-popover border rounded-md shadow-lg max-h-48 overflow-auto">
                                                {brandSuggestions.map((brand) => (
                                                    <div
                                                        key={brand}
                                                        className="px-3 py-2 cursor-pointer hover:bg-muted transition-colors text-sm"
                                                        onMouseDown={() => handleBrandSelect(brand)}
                                                    >
                                                        {brand}
                                                    </div>
                                                ))}
                                            </div>
                                        )}
                                    </div>
                                <div className="space-y-2 relative">
                                    <Label>Modelo *</Label>
                                    <Input
                                        ref={modelInputRef}
                                        value={formData.model}
                                        onChange={(e) => handleModelInputChange(e.target.value)}
                                        onFocus={() => {
                                            const models = CAR_MODELS[formData.brand] || [];
                                            if (models.length > 0) {
                                                setModelSuggestions(models);
                                                setShowModelSuggestions(true);
                                            }
                                        }}
                                        onBlur={() => setTimeout(() => setShowModelSuggestions(false), 200)}
                                        placeholder={formData.brand ? "Escriba el modelo..." : "Primero ingrese la marca"}
                                        disabled={!formData.brand}
                                        data-testid="appointment-model"
                                        autoComplete="off"
                                    />
                                    {showModelSuggestions && modelSuggestions.length > 0 && (
                                        <div className="absolute z-50 w-full mt-1 bg-popover border rounded-md shadow-lg max-h-48 overflow-auto">
                                            {modelSuggestions.map((model) => (
                                                <div
                                                    key={model}
                                                    className="px-3 py-2 cursor-pointer hover:bg-muted transition-colors text-sm"
                                                    onMouseDown={() => handleModelSelect(model)}
                                                >
                                                    {model}
                                                </div>
                                            ))}
                                        </div>
                                    )}
                                </div>
                                </div>
                            </div>

                            {/* Date & Time Slot */}
                            <div className="space-y-4">
                                <h3 className="font-heading text-lg flex items-center gap-2">
                                    <CalendarIcon className="w-4 h-4" />
                                    {formData.appointment_type === 'prioridad' ? 'Fecha (Prioridad)' : 'Fecha y Franja Horaria'}
                                </h3>
                                <div className={`grid grid-cols-1 ${formData.appointment_type !== 'prioridad' ? 'md:grid-cols-2' : ''} gap-4`}>
                                    <div className="space-y-2">
                                        <Label>Fecha de la Cita *</Label>
                                        <div className="flex justify-center border rounded-lg p-2 overflow-x-auto">
                                            <Calendar
                                                mode="single"
                                                selected={selectedDate}
                                                onSelect={handleDateSelect}
                                                locale={es}
                                                disabled={disabledDays}
                                                className="rounded-md"
                                            />
                                        </div>
                                        <p className="text-xs text-muted-foreground text-center">
                                            Fecha seleccionada: {format(selectedDate, "EEEE, d 'de' MMMM yyyy", { locale: es })}
                                        </p>
                                        {formData.appointment_type === 'prioridad' && (
                                            <div className="mt-2 p-3 rounded-lg bg-amber-500/10 border border-amber-500/30 text-amber-400 text-sm flex items-center gap-2" data-testid="priority-notice">
                                                <AlertCircle className="w-4 h-4 shrink-0" />
                                                Prioridad: se agenda inmediatamente sin importar franjas ni cupos.
                                            </div>
                                        )}
                                    </div>
                                    {formData.appointment_type !== 'prioridad' && (
                                    <div className="space-y-2">
                                        <Label className="flex items-center gap-2">
                                            <Clock className="w-4 h-4" />
                                            Franja Horaria *
                                        </Label>
                                        {isPvForm && (
                                            <p className="text-xs text-muted-foreground" data-testid="pv-slot-rule">Postventa: máximo 2 citas por franja, de lunes a viernes.</p>
                                        )}
                                        {!formSlots?.is_open ? (
                                            <div className="p-4 rounded-lg bg-red-500/10 border border-red-500/20 text-red-500 flex items-center gap-2">
                                                <AlertCircle className="w-5 h-5" />
                                                <span>{isPvForm && formSlots?.message ? formSlots.message : 'El día seleccionado no tiene servicio'}</span>
                                            </div>
                                        ) : loadingSlots ? (
                                            <div className="flex justify-center py-4">
                                                <div className="animate-spin rounded-full h-6 w-6 border-b-2 border-primary"></div>
                                            </div>
                                        ) : (
                                            <div className="space-y-2">
                                                {formSlots?.slots?.map((slot) => {
                                                    const isTimeAvailable = isSlotAvailableByTime(slot);
                                                    const isAvailable = slot.available && isTimeAvailable;
                                                    const isPastSlot = !isTimeAvailable;
                                                    
                                                    return (
                                                        <div
                                                            key={slot.id}
                                                            className={`p-3 rounded-lg border transition-all ${
                                                                formData.time_slot === slot.id
                                                                    ? 'border-primary bg-primary/10 cursor-pointer'
                                                                    : isAvailable
                                                                    ? 'border-border hover:border-primary/50 bg-card cursor-pointer'
                                                                    : isPastSlot
                                                                    ? 'border-border bg-muted/30 opacity-40 cursor-not-allowed'
                                                                    : 'border-border bg-muted/50 opacity-60 cursor-not-allowed'
                                                            }`}
                                                            onClick={() => isAvailable && handleTimeSlotChange(slot.id)}
                                                            data-testid={`slot-${slot.id}`}
                                                        >
                                                            <div className="flex items-center justify-between">
                                                                <div className="flex items-center gap-3">
                                                                    <div className={`w-4 h-4 rounded-full border-2 flex items-center justify-center ${
                                                                        formData.time_slot === slot.id
                                                                            ? 'border-primary bg-primary'
                                                                            : 'border-muted-foreground'
                                                                    }`}>
                                                                        {formData.time_slot === slot.id && (
                                                                            <div className="w-2 h-2 rounded-full bg-white" />
                                                                        )}
                                                                    </div>
                                                                    <div>
                                                                        <p className={`font-medium ${isPastSlot ? 'line-through text-muted-foreground' : ''}`}>
                                                                            {slot.name}
                                                                            {isPastSlot && <span className="text-xs ml-2 text-red-400">(Franja pasada)</span>}
                                                                        </p>
                                                                        <p className="text-sm text-muted-foreground">
                                                                            {slot.start} - {slot.end}
                                                                        </p>
                                                                    </div>
                                                                </div>
                                                                <div className="flex items-center gap-2">
                                                                    <Users className="w-4 h-4 text-muted-foreground" />
                                                                    <span className={`text-sm font-medium ${
                                                                        isPastSlot
                                                                            ? 'text-muted-foreground'
                                                                            : slot.remaining === 0
                                                                            ? 'text-red-500'
                                                                            : slot.remaining <= 3
                                                                            ? 'text-yellow-500'
                                                                            : 'text-green-500'
                                                                    }`}>
                                                                        {slot.remaining} / {slot.capacity}
                                                                    </span>
                                                                </div>
                                                            </div>
                                                        </div>
                                                    );
                                                })}
                                                <p className="text-xs text-muted-foreground">
                                                    * Registro hasta las {formSlots?.last_registration}
                                                </p>
                                                {format(selectedDate, 'yyyy-MM-dd') === format(new Date(), 'yyyy-MM-dd') && (
                                                    <p className="text-xs text-cyan-400 mt-1">
                                                        * Las franjas ya finalizadas no están disponibles
                                                    </p>
                                                )}
                                            </div>
                                        )}
                                    </div>
                                    )}
                                </div>
                            </div>

                            {/* Services by Category */}
                            {formData.appointment_type === 'postventa' ? (
                            <div className="space-y-4">
                                <h3 className="font-heading text-lg flex items-center gap-2">
                                    <Package className="w-4 h-4" />
                                    Servicios de Postventa
                                </h3>
                                <p className="text-sm text-muted-foreground -mt-2">
                                    Agrega los servicios que se harán. El valor puede ser $0, y puedes marcar &quot;Sin pago&quot; los que no se cobran.
                                </p>
                                <PostventaServicesTable
                                    rows={postventaServices}
                                    onChange={setPostventaServices}
                                    catalog={serviceCatalog}
                                />
                            </div>
                            ) : (
                            <div className="space-y-4">
                                <h3 className="font-heading text-lg flex items-center gap-2">
                                    <Package className="w-4 h-4" />
                                    Servicios *
                                </h3>
                                <Accordion type="multiple" className="w-full">
                                    {Object.entries(serviceCatalog).map(([categoryId, category]) => (
                                        <AccordionItem key={categoryId} value={categoryId}>
                                            <AccordionTrigger className="hover:no-underline">
                                                <div className="flex items-center gap-2">
                                                    <span className="font-medium">{category.name}</span>
                                                    {selectedServices.filter(s => 
                                                        category.services.some(cs => cs.id === s.serviceId)
                                                    ).length > 0 && (
                                                        <span className="text-xs bg-primary text-primary-foreground px-2 py-0.5 rounded-full">
                                                            {selectedServices.filter(s => 
                                                                category.services.some(cs => cs.id === s.serviceId)
                                                            ).length}
                                                        </span>
                                                    )}
                                                </div>
                                            </AccordionTrigger>
                                            <AccordionContent>
                                                {category.groups && (
                                                    <AccessoryGroups
                                                        category={category}
                                                        isSelected={(id) => selectedServices.some(s => s.serviceId === id)}
                                                        onSetGroup={(group, ids) => setSelectedServices(prev => applyAccessoryGroup(
                                                            prev, group, ids, s => s.serviceId,
                                                            o => ({ serviceId: o.id, serviceName: o.name, category: category.name, price: 0 }),
                                                        ))}
                                                        renderPrice={() => null /* el valor se escribe abajo, en Servicios seleccionados */}
                                                    />
                                                )}
                                                <div className="space-y-2 pt-2">
                                                    {(category.groups ? [] : category.services).map((service) => {
                                                        const isSelected = selectedServices.some(s => s.serviceId === service.id);
                                                        const selectedService = selectedServices.find(s => s.serviceId === service.id);
                                                        const showParts = isSelected && serviceRequiresParts(service.id);
                                                        return (
                                                            <div
                                                                key={service.id}
                                                                className={`p-3 rounded-lg border transition-colors ${
                                                                    isSelected ? 'border-primary bg-primary/5' : 'border-border'
                                                                }`}
                                                            >
                                                                <div className="flex items-center gap-3">
                                                                    <Checkbox
                                                                        id={`svc-${service.id}`}
                                                                        checked={isSelected}
                                                                        onCheckedChange={() => handleServiceToggle(service.id, service.name, category.name)}
                                                                        data-testid={`service-${service.id}`}
                                                                    />
                                                                    <label 
                                                                        htmlFor={`svc-${service.id}`} 
                                                                        className="flex-1 cursor-pointer"
                                                                    >
                                                                        <ServiceCatalogLabel service={service} />
                                                                    </label>
                                                                    {isSelected && (
                                                                        <span className="text-xs text-primary shrink-0">Valor abajo ↓</span>
                                                                    )}
                                                                </div>
                                                                {isSelected && service.id === 'ppf_partes' && (
                                                                    <div className="mt-3 pt-3 border-t border-border/50 space-y-1">
                                                                        <p className="text-xs text-muted-foreground">Partes a proteger con PPF:</p>
                                                                        <PpfPartsPicker
                                                                            value={selectedService?.ppf_parts || []}
                                                                            onChange={(parts) => setSelectedServices(prev => prev.map(s => (s.serviceId === service.id ? { ...s, ppf_parts: parts } : s)))}
                                                                            testId="appointment-ppf-parts"
                                                                        />
                                                                    </div>
                                                                )}
                                                                {isSelected && (
                                                                    <>
                                                                        <UltrasecureFilmPicker
                                                                            service={service}
                                                                            films={category.films}
                                                                            value={selectedService?.film}
                                                                            price={selectedService?.price}
                                                                            onPick={(pick) => handleFilmPick(service.id, pick)}
                                                                            className="mt-3 pt-3 border-t border-border/50"
                                                                        />
                                                                        <div className="mt-1 text-right">
                                                                            <SuggestedPriceHint service={service} price={selectedService?.price} />
                                                                        </div>
                                                                    </>
                                                                )}
                                                                {/* Vehicle parts selection for polarizado services */}
                                                                {showParts && (
                                                                    <div className="mt-3 pt-3 border-t border-border/50">
                                                                        <div className="flex items-center justify-between mb-2">
                                                                            <p className="text-xs text-muted-foreground flex items-center gap-1">
                                                                                <Car className="w-3 h-3" />
                                                                                Selecciona las partes del vehículo:
                                                                            </p>
                                                                            <Button
                                                                                type="button"
                                                                                size="sm"
                                                                                variant={selectedService?.parts?.length === VEHICLE_PARTS.length ? 'default' : 'outline'}
                                                                                onClick={(e) => {
                                                                                    e.stopPropagation();
                                                                                    handleSelectAllParts(service.id);
                                                                                }}
                                                                                data-testid={`select-all-parts-${service.id}`}
                                                                                className="h-7 text-xs"
                                                                            >
                                                                                {selectedService?.parts?.length === VEHICLE_PARTS.length ? '✓ Completo' : 'Completo'}
                                                                            </Button>
                                                                        </div>
                                                                        <div className="grid grid-cols-2 sm:grid-cols-3 gap-2">
                                                                            {VEHICLE_PARTS.map((part) => {
                                                                                const isPartSelected = selectedService?.parts?.includes(part.id);
                                                                                return (
                                                                                    <div
                                                                                        key={part.id}
                                                                                        className={`flex items-center gap-2 p-2 rounded cursor-pointer transition-colors ${
                                                                                            isPartSelected 
                                                                                                ? 'bg-cyan-500/20 border border-cyan-500/40' 
                                                                                                : 'bg-muted/30 hover:bg-muted/50 border border-transparent'
                                                                                        }`}
                                                                                        onClick={(e) => {
                                                                                            e.stopPropagation();
                                                                                            handlePartToggle(service.id, part.id);
                                                                                        }}
                                                                                        data-testid={`part-${service.id}-${part.id}`}
                                                                                    >
                                                                                        <div className={`w-4 h-4 rounded border-2 flex items-center justify-center transition-colors ${
                                                                                            isPartSelected 
                                                                                                ? 'bg-cyan-500 border-cyan-500' 
                                                                                                : 'border-muted-foreground/50'
                                                                                        }`}>
                                                                                            {isPartSelected && (
                                                                                                <svg className="w-3 h-3 text-white" fill="none" viewBox="0 0 24 24" stroke="currentColor">
                                                                                                    <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={3} d="M5 13l4 4L19 7" />
                                                                                                </svg>
                                                                                            )}
                                                                                        </div>
                                                                                        <span className="text-xs select-none">
                                                                                            {part.name}
                                                                                        </span>
                                                                                    </div>
                                                                                );
                                                                            })}
                                                                        </div>
                                                                        {selectedService?.parts?.length > 0 && (
                                                                            <p className="text-xs text-cyan-400 mt-2">
                                                                                {selectedService.parts.length} parte(s) seleccionada(s)
                                                                            </p>
                                                                        )}
                                                                    </div>
                                                                )}
                                                            </div>
                                                        );
                                                    })}
                                                </div>
                                                {SUNROOF_CATEGORIES.includes(categoryId) && (
                                                    <SunroofAddon value={sunroof} onChange={setSunroof} testId={`sunroof-${categoryId}`} className="mt-2" />
                                                )}
                                            </AccordionContent>
                                        </AccordionItem>
                                    ))}
                                </Accordion>

                                {/* Custom Service Input */}
                                <div className="p-4 rounded-lg border border-dashed border-muted-foreground/50 space-y-3">
                                    <Label className="flex items-center gap-2 text-muted-foreground">
                                        <PlusCircle className="w-4 h-4" />
                                        Agregar Servicio/Producto Personalizado
                                    </Label>
                                    <div className="flex flex-col sm:flex-row gap-2">
                                        <Input
                                            value={customServiceName}
                                            onChange={(e) => setCustomServiceName(e.target.value)}
                                            placeholder="Nombre del servicio o producto"
                                            className="flex-1"
                                            data-testid="custom-service-name"
                                        />
                                        <div className="flex items-center gap-2">
                                            <div className="flex items-center gap-1 flex-1 sm:flex-initial">
                                                <span className="text-sm text-muted-foreground">$</span>
                                                <Input
                                                    type="number"
                                                    min="0"
                                                    value={customServicePrice}
                                                    onChange={(e) => setCustomServicePrice(e.target.value)}
                                                    placeholder="Valor"
                                                    className="w-full sm:w-28"
                                                    data-testid="custom-service-price"
                                                />
                                            </div>
                                            <Button
                                                type="button"
                                                variant="outline"
                                                size="icon"
                                                onClick={handleAddCustomService}
                                                className="flex-shrink-0"
                                                data-testid="add-custom-service-btn"
                                            >
                                                <Plus className="w-4 h-4" />
                                            </Button>
                                        </div>
                                    </div>
                                </div>

                                {/* Selected Services Summary */}
                                {selectedServices.length > 0 && (
                                    <div className="p-4 rounded-lg bg-primary/10 border border-primary/30 space-y-3">
                                        <p className="font-medium">Servicios seleccionados <span className="text-xs font-normal text-muted-foreground">· escribe aquí el valor de cada uno</span></p>
                                        <div className="space-y-3">
                                            {selectedServices.map((svc) => (
                                                <div key={svc.serviceId} className="text-sm">
                                                    <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2">
                                                        <div className="flex items-center gap-2 flex-1 min-w-0">
                                                            {svc.isCustom && (
                                                                <span className="text-xs bg-yellow-500/20 text-yellow-500 px-1.5 py-0.5 rounded flex-shrink-0">
                                                                    Personalizado
                                                                </span>
                                                            )}
                                                            <span className="font-medium truncate">{svc.serviceName}{svc.film_label ? ` · ${svc.film_label}` : ''}{svc.ppf_parts?.length ? ` · ${svc.ppf_parts.length} parte(s)` : ''}</span>
                                                        </div>
                                                        <div className="flex items-center justify-between sm:justify-end gap-2 flex-shrink-0">
                                                            <div className="flex items-center gap-1">
                                                                <span className="text-sm text-muted-foreground">$</span>
                                                                <Input
                                                                    type="number"
                                                                    min="0"
                                                                    inputMode="numeric"
                                                                    value={svc.price || ''}
                                                                    onChange={(e) => handleServicePriceChange(svc.serviceId, e.target.value)}
                                                                    placeholder="Valor"
                                                                    className={`w-36 h-9 text-right font-mono ${svc.price ? '' : 'border-amber-500/60'}`}
                                                                    data-testid={`price-${svc.serviceId}`}
                                                                />
                                                            </div>
                                                            <Button
                                                                type="button"
                                                                variant="ghost"
                                                                size="icon"
                                                                className="h-6 w-6 text-red-500 hover:text-red-600"
                                                                onClick={() => handleRemoveService(svc.serviceId)}
                                                            >
                                                                <Trash2 className="w-3 h-3" />
                                                            </Button>
                                                        </div>
                                                    </div>
                                                    {allowsRemoval(svc) && (
                                                        <div className="mt-1.5 flex sm:justify-end">
                                                            <RemovalCostInput
                                                                value={svc.removal_cost}
                                                                onChange={(v) => handleServiceDiscountChange(svc.serviceId, { removal_cost: v })}
                                                                testId={`appointment-removal-${svc.serviceId}`}
                                                            />
                                                        </div>
                                                    )}
                                                    <div className="mt-1.5 flex sm:justify-end">
                                                        <ItemDiscountInput
                                                            base={svcLineBase(svc)}
                                                            type={svc.discount_type}
                                                            value={svc.discount_value}
                                                            onChange={(patch) => handleServiceDiscountChange(svc.serviceId, patch)}
                                                            testId={`appointment-discount-${svc.serviceId}`}
                                                        />
                                                    </div>
                                                    {/* Show selected parts for polarizado services */}
                                                    {svc.parts && svc.parts.length > 0 && (
                                                        <div className="mt-1 ml-4 flex flex-wrap gap-1">
                                                            {svc.parts.map(partId => {
                                                                const part = VEHICLE_PARTS.find(p => p.id === partId);
                                                                return (
                                                                    <span 
                                                                        key={partId}
                                                                        className="text-xs bg-cyan-500/20 text-cyan-400 px-2 py-0.5 rounded"
                                                                    >
                                                                        {part?.name || partId}
                                                                    </span>
                                                                );
                                                            })}
                                                        </div>
                                                    )}
                                                </div>
                                            ))}
                                        </div>
                                        {sunroof.enabled && (
                                            <div className="flex justify-between text-sm text-amber-400" data-testid="summary-sunroof">
                                                <span>+ Sunroof (adicional)</span>
                                                <span className="font-mono">{formatCurrency(parseFloat(sunroof.price) || 0)}</span>
                                            </div>
                                        )}
                                        {removalTotal() > 0 && (
                                            <div className="flex justify-between text-sm text-orange-300" data-testid="summary-removal">
                                                <span>+ {REMOVAL_LABEL}</span>
                                                <span className="font-mono">{formatCurrency(removalTotal())}</span>
                                            </div>
                                        )}
                                        {itemsDiscountTotal() > 0 && (
                                            <div className="flex justify-between text-sm text-emerald-300" data-testid="summary-items-discount">
                                                <span>Descuentos por ítem (antes de IVA)</span>
                                                <span className="font-mono">-{formatCurrency(itemsDiscountTotal())}</span>
                                            </div>
                                        )}
                                        <div className="flex justify-between font-bold pt-2 border-t border-primary/30">
                                            <span>Total:</span>
                                            <span className="text-primary">{formatCurrency(calculateTotal())}</span>
                                        </div>
                                        {discountApplied && (
                                            <div className="pt-2 mt-2 border-t border-emerald-500/30 space-y-1 text-sm" data-testid="appointment-discount-summary">
                                                <div className="flex justify-between text-emerald-300">
                                                    <span>Descuento ({discountApplied.code}
                                                        {discountApplied.discount_type === 'percentage' ? ` · ${discountApplied.discount_value}%` : ''})
                                                    </span>
                                                    <span className="font-mono">-{formatCurrency(codeDiscountAmount())}</span>
                                                </div>
                                                <div className="flex justify-between font-bold text-emerald-300">
                                                    <span>Total con descuento:</span>
                                                    <span>{formatCurrency(totalWithDiscounts())}</span>
                                                </div>
                                            </div>
                                        )}
                                    </div>
                                )}
                            </div>
                            )}

                            {/* Código de descuento */}
                            <div className="space-y-2 p-3 rounded-lg border border-emerald-500/30 bg-emerald-500/5">
                                <Label htmlFor="discount_code" className="flex items-center gap-2 text-emerald-400">
                                    <DollarSign className="w-4 h-4" />
                                    Código de descuento (opcional)
                                </Label>
                                <div className="flex gap-2">
                                    <Input
                                        id="discount_code"
                                        value={formData.discount_code}
                                        onChange={(e) => {
                                            const v = e.target.value.toUpperCase();
                                            setFormData(prev => ({ ...prev, discount_code: v }));
                                            if (discountApplied && v !== discountApplied.code) setDiscountApplied(null);
                                        }}
                                        placeholder="Ej: PROMO10"
                                        disabled={!!discountApplied}
                                        data-testid="appointment-discount-input"
                                    />
                                    {discountApplied ? (
                                        <Button
                                            type="button"
                                            variant="outline"
                                            onClick={handleRemoveDiscount}
                                            data-testid="appointment-discount-remove-btn"
                                        >
                                            Quitar
                                        </Button>
                                    ) : (
                                        <Button
                                            type="button"
                                            variant="outline"
                                            onClick={handleValidateDiscount}
                                            disabled={validatingDiscount || !formData.discount_code || calculateTotal() <= 0}
                                            data-testid="appointment-discount-apply-btn"
                                        >
                                            {validatingDiscount ? 'Validando...' : 'Aplicar'}
                                        </Button>
                                    )}
                                </div>
                                {discountApplied && (
                                    <p className="text-xs text-emerald-300" data-testid="appointment-discount-applied-msg">
                                        Descuento aplicado: -{formatCurrency(codeDiscountAmount())} · Total: {formatCurrency(totalWithDiscounts())}
                                    </p>
                                )}
                            </div>

                            {/* Notes */}
                            <div className="space-y-2">
                                <Label htmlFor="notes">Notas</Label>
                                <Textarea
                                    id="notes"
                                    value={formData.notes}
                                    onChange={(e) => setFormData(prev => ({ ...prev, notes: e.target.value }))}
                                    placeholder="Observaciones adicionales..."
                                    data-testid="appointment-notes"
                                />
                            </div>

                            {/* Confirmation PIN o Código de autorización */}
                            {formData.appointment_type === 'prioridad' ? (
                                <div className="space-y-2 p-3 rounded-lg border border-amber-500/30 bg-amber-500/5">
                                    <Label htmlFor="authorization_code" className="flex items-center gap-2 text-amber-400">
                                        <AlertCircle className="w-4 h-4" />
                                        Tu PIN (5 dígitos) *
                                    </Label>
                                    <Input
                                        id="authorization_code"
                                        type="password"
                                        inputMode="numeric"
                                        autoComplete="off"
                                        maxLength={10}
                                        value={formData.authorization_code}
                                        onChange={(e) => setFormData(prev => ({ ...prev, authorization_code: e.target.value.replace(/\D/g, '') }))}
                                        placeholder="Tu PIN personal"
                                        required
                                        data-testid="appointment-auth-code-input"
                                    />
                                    <p className="text-xs text-muted-foreground">
                                        La cita por prioridad se autoriza con tu PIN personal.
                                    </p>
                                    <div className="mt-2">
                                        <Label htmlFor="priority_reason" className="text-xs">Motivo de prioridad (opcional)</Label>
                                        <Input
                                            id="priority_reason"
                                            value={formData.priority_reason}
                                            onChange={(e) => setFormData(prev => ({ ...prev, priority_reason: e.target.value }))}
                                            placeholder="Ej: Cliente VIP, emergencia..."
                                            data-testid="appointment-priority-reason"
                                        />
                                    </div>
                                </div>
                            ) : formData.appointment_type === 'postventa' ? (
                                <div className="space-y-3 p-3 rounded-lg border border-emerald-500/30 bg-emerald-500/5" data-testid="postventa-section">
                                    <div className="space-y-2">
                                        <Label htmlFor="postventa_motivo">Motivo de la postventa *</Label>
                                        <Textarea
                                            id="postventa_motivo"
                                            value={formData.postventa_motivo}
                                            onChange={(e) => setFormData(prev => ({ ...prev, postventa_motivo: e.target.value }))}
                                            placeholder="Describe qué se debe revisar o corregir..."
                                            className="h-20"
                                            data-testid="appointment-postventa-motivo"
                                        />
                                        {formData.original_order_id && (
                                            <p className="text-xs text-muted-foreground">Vinculada al último servicio registrado de este cliente.</p>
                                        )}
                                    </div>
                                    <div className="space-y-2">
                                        <Label htmlFor="postventa_code" className="flex items-center gap-2 text-emerald-400">
                                            <Lock className="w-4 h-4" />
                                            Tu PIN (5 dígitos) *
                                        </Label>
                                        <Input
                                            id="postventa_code"
                                            type="password"
                                            inputMode="numeric"
                                            autoComplete="off"
                                            maxLength={10}
                                            value={formData.postventa_code}
                                            onChange={(e) => setFormData(prev => ({ ...prev, postventa_code: e.target.value.replace(/\D/g, '') }))}
                                            placeholder="Tu PIN personal"
                                            data-testid="appointment-postventa-code"
                                        />
                                    </div>
                                </div>
                            ) : (
                                <div className="space-y-2 p-3 rounded-lg border border-amber-500/30 bg-amber-500/5">
                                    <Label htmlFor="confirmation_pin" className="flex items-center gap-2 text-amber-400">
                                        <AlertCircle className="w-4 h-4" />
                                        Tu PIN (5 dígitos) *
                                    </Label>
                                    <Input
                                        id="confirmation_pin"
                                        type="password"
                                        inputMode="numeric"
                                        autoComplete="off"
                                        maxLength={10}
                                        value={formData.confirmation_pin}
                                        onChange={(e) => setFormData(prev => ({ ...prev, confirmation_pin: e.target.value.replace(/\D/g, '') }))}
                                        placeholder="Tu PIN personal"
                                        required
                                        data-testid="appointment-pin-input"
                                    />
                                    <p className="text-xs text-muted-foreground">
                                        La cita se confirma con tu PIN personal, el mismo con el que entras.
                                    </p>
                                </div>
                            )}

                            <Button 
                                type="submit" 
                                className="w-full brand-glow" 
                                data-testid="submit-appointment-btn"
                                disabled={
                                    (selectedServices.length === 0 && formData.appointment_type !== 'postventa') ||
                                    (formData.appointment_type === 'franja' && (!slotsAvailability?.is_open || !formData.confirmation_pin)) ||
                                    (formData.appointment_type === 'prioridad' && !formData.authorization_code) ||
                                    (formData.appointment_type === 'postventa' && (!formSlots?.is_open || !formData.postventa_code))
                                }
                            >
                                <DollarSign className="w-4 h-4 mr-2" />
                                Agendar Cita - {formatCurrency(totalWithDiscounts())}
                            </Button>
                        </form>
                    </DialogContent>
                </Dialog>

                <AppointmentConfirmDialog
                    open={confirmOpen}
                    onOpenChange={setConfirmOpen}
                    sections={confirmOpen ? confirmSections() : []}
                    onConfirm={createAppointment}
                    submitting={submitting}
                />

                {/* Placa o documento ya registrados */}
                <Dialog open={!!existingMatch} onOpenChange={(open) => !open && setExistingMatch(null)}>
                    <DialogContent
                        className="max-w-md"
                        onInteractOutside={(e) => e.preventDefault()}
                        data-testid="existing-client-dialog"
                    >
                        {existingMatch && (
                            <>
                                <DialogHeader>
                                    <DialogTitle className="font-heading text-xl">
                                        {existingMatch.source === 'plate' ? 'Esta placa ya está registrada' : 'Este documento ya está registrado'}
                                    </DialogTitle>
                                    <DialogDescription>
                                        {existingMatch.source === 'plate' ? 'Placa' : 'Documento'} <strong>{existingMatch.value}</strong> tiene{' '}
                                        {existingMatch.data.total_orders} servicio(s) registrado(s). ¿Cómo desea registrar esta cita?
                                    </DialogDescription>
                                </DialogHeader>
                                {existingMatch.data.last_order && (
                                    <div className="rounded-lg border p-3 text-sm space-y-1">
                                        <p className="text-muted-foreground">Último servicio</p>
                                        <div className="flex items-center justify-between gap-2">
                                            <PlateBadge plate={existingMatch.data.last_order.plate} size="md" />
                                            <OrderStatusBadge status={existingMatch.data.last_order.status} />
                                        </div>
                                        <p>
                                            {existingMatch.data.client_data?.client_name} · {existingMatch.data.last_order.date} · {existingMatch.data.last_order.order_code}
                                        </p>
                                        {existingMatch.data.last_order.services?.length > 0 && (
                                            <p className="text-muted-foreground">{existingMatch.data.last_order.services.join(', ')}</p>
                                        )}
                                    </div>
                                )}
                                <div className="flex flex-col sm:flex-row gap-2">
                                    <Button
                                        type="button"
                                        variant="outline"
                                        className="sm:flex-1"
                                        onClick={() => applyExistingMatch(false)}
                                        data-testid="existing-as-new-btn"
                                    >
                                        Servicio nuevo
                                    </Button>
                                    <Button
                                        type="button"
                                        className="sm:flex-1 brand-glow"
                                        onClick={() => applyExistingMatch(true)}
                                        data-testid="existing-as-postventa-btn"
                                    >
                                        Es postventa
                                    </Button>
                                </div>
                            </>
                        )}
                    </DialogContent>
                </Dialog>
            </div>

            <CallbellLeadsPanel
                refreshKey={callbellRefresh}
                onSynced={() => { fetchOrders(selectedDate); fetchSlotsAvailability(selectedDate); }}
                onSchedule={(lead) => {
                    resetForm();
                    const f = lead.fields || {};
                    const pay = f.pago ? `Pago: ${payLabel(f.pago)}` : '';
                    setFormData(prev => ({
                        ...prev,
                        client_name: f.nombre || lead.name || '',
                        client_phone: (f.telefono || lead.phone || '').replace(/[^\d]/g, '').replace(/^57(?=\d{10}$)/, ''),
                        client_email: f.email || '',
                        client_cedula: f.cedula || '',
                        plate: (f.placa || '').toUpperCase().replace(/[^A-Z0-9]/g, ''),
                        brand: f.marca || '',
                        model: f.modelo || '',
                        notes: [`Lead de Callbell`, f.servicio && `Servicio: ${f.servicio}`, f.valor && `Valor acordado: ${formatCurrency(f.valor)}`, pay,
                            (f.fecha || f.hora) && `Pidió: ${[f.fecha, f.hora].filter(Boolean).join(' ')}`].filter(Boolean).join(' · '),
                    }));
                    // El servicio que escribió el cliente queda seleccionado con el valor acordado (editable)
                    if (f.servicio_id) {
                        setSelectedServices([{ serviceId: f.servicio_id, serviceName: f.servicio_nombre || f.servicio, category: f.servicio_categoria || '',
                            price: Number(f.valor) || 0, parts: serviceRequiresParts(f.servicio_id) ? [] : undefined }]);
                    }
                    setCallbellLead(lead);
                    setDialogOpen(true);
                }}
            />

            {/* Calendar and Schedule */}
            <div className="grid lg:grid-cols-3 gap-6">
                {/* Calendar */}
                <Card className="card-hover">
                    <CardHeader>
                        <CardTitle className="font-heading text-lg flex items-center gap-2">
                            <CalendarIcon className="w-5 h-5 text-primary" />
                            Calendario
                        </CardTitle>
                    </CardHeader>
                    <CardContent className="flex justify-center">
                        <Calendar
                            mode="single"
                            selected={selectedDate}
                            onSelect={handleDateSelect}
                            locale={es}
                            className="rounded-md border"
                            disabled={disabledDays}
                            data-testid="appointment-calendar"
                        />
                    </CardContent>
                    <CardContent className="pt-0">
                        <div className="p-3 rounded-lg bg-muted/50 text-sm space-y-1">
                            <p className="font-medium">Horarios de operación:</p>
                            <p className="text-muted-foreground">Lun-Vie: 8:30 AM - 6:00 PM</p>
                            <p className="text-muted-foreground">Sábados: 7:30 AM - 6:00 PM</p>
                            <p className="text-red-400 text-xs mt-1">Domingos: Cerrado</p>
                        </div>
                    </CardContent>
                </Card>

                {/* Schedule */}
                <Card className="lg:col-span-2 card-hover">
                    <CardHeader>
                        <CardTitle className="font-heading text-lg flex items-center gap-2">
                            <Clock className="w-5 h-5 text-primary" />
                            {format(selectedDate, "EEEE, d 'de' MMMM", { locale: es })}
                        </CardTitle>
                    </CardHeader>
                    <CardContent>
                        {loading || loadingSlots ? (
                            <div className="flex justify-center py-8">
                                <div className="animate-spin rounded-full h-8 w-8 border-b-2 border-primary"></div>
                            </div>
                        ) : !slotsAvailability?.is_open ? (
                            <div className="flex flex-col items-center justify-center py-12 text-muted-foreground">
                                <AlertCircle className="w-16 h-16 mb-4 text-red-400" />
                                <p className="text-lg font-medium">Día no disponible</p>
                                <p className="text-sm">{slotsAvailability?.message || 'Selecciona otro día'}</p>
                            </div>
                        ) : (
                            <div className="space-y-4">
                                {slotsAvailability?.slots?.map((slot) => {
                                    const slotOrders = ordersBySlot[slot.id] || [];
                                    return (
                                        <div 
                                            key={slot.id}
                                            className="rounded-lg border bg-card overflow-hidden"
                                            data-testid={`time-slot-${slot.id}`}
                                        >
                                            <div className="flex items-center justify-between p-3 bg-muted/30 border-b">
                                                <div>
                                                    <p className="font-medium">{slot.name}</p>
                                                    <p className="text-sm text-muted-foreground font-mono">
                                                        {slot.start} - {slot.end}
                                                    </p>
                                                </div>
                                                <div className={`px-3 py-1 rounded-full text-sm font-medium flex items-center gap-1 ${
                                                    slot.remaining === 0
                                                        ? 'bg-red-500/10 text-red-500'
                                                        : slot.remaining <= 3
                                                        ? 'bg-yellow-500/10 text-yellow-500'
                                                        : 'bg-green-500/10 text-green-500'
                                                }`}>
                                                    <Users className="w-3 h-3" />
                                                    {slot.remaining} disponibles
                                                </div>
                                            </div>
                                            <div className="p-3">
                                                {slotOrders.length === 0 ? (
                                                    <p className="text-sm text-muted-foreground text-center py-2">
                                                        Sin citas agendadas
                                                    </p>
                                                ) : (
                                                    <div className="space-y-2">
                                                        {slotOrders.map((order) => (
                                                            <div 
                                                                key={order.id}
                                                                className="flex items-center justify-between p-2 rounded bg-muted/30 hover:bg-muted/50 transition-colors gap-2"
                                                                data-testid={`order-card-${order.order_code}`}
                                                            >
                                                                <CarAvatar photoUrl={order.profile_photo_url} size={40} />
                                                                <div className="flex-1 min-w-0">
                                                                    <div className="flex items-center gap-2 flex-wrap">
                                                                        {/* Hora específica */}
                                                                        {order.scheduled_time && (
                                                                            <span className="text-sm font-mono font-bold text-cyan-400 bg-cyan-500/10 px-2 py-0.5 rounded">
                                                                                {order.scheduled_time}
                                                                            </span>
                                                                        )}
                                                                        <PlateBadge plate={order.plate} size="md" />
                                                                        {order.sin_placa && (
                                                                            <>
                                                                                <span className="text-[10px] px-1.5 py-0.5 rounded bg-amber-500/20 text-amber-300" data-testid={`sin-placa-${order.id}`}>Auto nuevo · sin placa</span>
                                                                                <button type="button" className="text-xs text-primary underline"
                                                                                    onClick={async (e) => {
                                                                                        e.stopPropagation();
                                                                                        const plate = (window.prompt('Placa real del vehículo (6 letras y números):') || '').trim().toUpperCase().replace(/[^A-Z0-9]/g, '');
                                                                                        if (!plate) return;
                                                                                        try {
                                                                                            const { data } = await ordersAPI.setPlate(order.id, plate);
                                                                                            toast.success(data.message);
                                                                                            fetchOrders(selectedDate);
                                                                                        } catch (err) {
                                                                                            toast.error(err.response?.data?.detail || 'No se pudo poner la placa');
                                                                                        }
                                                                                    }}
                                                                                    data-testid={`poner-placa-${order.id}`}>Poner placa</button>
                                                                            </>
                                                                        )}
                                                                        <PostventaBadge order={order} />
                                                                        <p className="font-medium truncate">{order.client_name}</p>
                                                                        <span className="text-xs text-muted-foreground font-mono flex items-center gap-1">
                                                                            <QrCode className="w-3 h-3" />
                                                                            {order.order_code}
                                                                        </span>
                                                                    </div>
                                                                    <p className="text-sm text-muted-foreground">
                                                                        {order.brand} {order.model}
                                                                    </p>
                                                                    {order.created_by_name && (
                                                                        <p className="text-xs text-purple-400 flex items-center gap-1 mt-0.5" data-testid={`asesor-tag-${order.id}`}>
                                                                            <UserCog className="w-3 h-3" />
                                                                            Asesor: {order.created_by_name}
                                                                        </p>
                                                                    )}
                                                                    {order.source === 'callbell' && (
                                                                        <p className="text-xs text-emerald-400 mt-0.5" data-testid={`callbell-tag-${order.id}`}>
                                                                            Llegó del bot de Callbell
                                                                            {order.callbell_attended_by && <> · Atendió {order.callbell_attended_by}</>}
                                                                            {order.callbell_assigned_name && order.callbell_assigned_name !== order.callbell_attended_by && <> · Asignado a {order.callbell_assigned_name}</>}
                                                                            {order.callbell_href && <> · <a href={order.callbell_href} target="_blank" rel="noreferrer" className="underline">ver chat</a></>}
                                                                        </p>
                                                                    )}
                                                                    <CheckinByTag order={order} className="mt-1" />
                                                                </div>
                                                                <div className="flex items-center gap-2 shrink-0">
                                                                    <div className="hidden sm:flex gap-1">
                                                                        {order.services?.slice(0, 2).map((s, idx) => (
                                                                            <ServiceBadge key={idx} service={s.service || s} />
                                                                        ))}
                                                                    </div>
                                                                    {order.status === 'agendado' && (
                                                                        <Button
                                                                            size="sm"
                                                                            onClick={(e) => { e.stopPropagation(); navigate(`/checkin?code=${encodeURIComponent(order.order_code || order.plate)}`); }}
                                                                            className="bg-violet-600 hover:bg-violet-700 text-white"
                                                                            data-testid={`checkin-btn-${order.id}`}
                                                                        >
                                                                            <QrCode className="w-3 h-3 mr-1" />
                                                                            Hacer check-in
                                                                        </Button>
                                                                    )}
                                                                    {order.status === 'agendado' && (
                                                                        <Button
                                                                            size="sm"
                                                                            variant="outline"
                                                                            onClick={(e) => { e.stopPropagation(); openReschedule(order); }}
                                                                            className="border-cyan-500/40 text-cyan-400 hover:bg-cyan-500/10"
                                                                            data-testid={`reschedule-btn-${order.id}`}
                                                                        >
                                                                            <CalendarClock className="w-3 h-3 mr-1" />
                                                                            Reagendar
                                                                        </Button>
                                                                    )}
                                                                    <Button
                                                                        size="sm"
                                                                        variant="outline"
                                                                        onClick={(e) => { e.stopPropagation(); openNotify(order); }}
                                                                        className="border-green-500/40 text-green-400 hover:bg-green-500/10"
                                                                        data-testid={`notify-btn-${order.id}`}
                                                                    >
                                                                        <Send className="w-3 h-3 mr-1" />
                                                                        Notificar
                                                                    </Button>
                                                                    <ServiceInfoButton orderId={order.id} />
                                                                    <UpdateOrderButton order={order} onUpdated={() => fetchOrders(selectedDate)} />
                                                                    <OrderStatusBadge status={order.status} />
                                                                </div>
                                                            </div>
                                                        ))}
                                                    </div>
                                                )}
                                            </div>
                                        </div>
                                    );
                                })}
                            </div>
                        )}
                    </CardContent>
                </Card>
            </div>

            {/* Notificaciones: reenviar correo/WhatsApp y corregir contacto */}
            <AppointmentNotifications />

            {/* Dialog Notificar al cliente (WhatsApp o correo) */}
            <Dialog open={!!notifyOrder} onOpenChange={(v) => !v && setNotifyOrder(null)}>
                <DialogContent className="max-w-md">
                    <DialogHeader>
                        <DialogTitle className="flex items-center gap-2">
                            <Send className="w-5 h-5 text-green-400" /> Notificar al cliente
                        </DialogTitle>
                        <DialogDescription>
                            {notifyOrder && <>Se envía la confirmación de la cita de <strong>{notifyOrder.client_name}</strong> ({notifyOrder.plate}) con su fecha, franja y servicios.</>}
                        </DialogDescription>
                    </DialogHeader>
                    {notifyOrder && (
                        <div className="space-y-4">
                            <div className="space-y-2">
                                <Label>WhatsApp</Label>
                                <Button
                                    variant="outline"
                                    className="w-full bg-green-500/10 border-green-500/30 hover:bg-green-500/20 text-green-500"
                                    onClick={notifyWhatsApp}
                                    disabled={!notifyOrder.client_phone}
                                    data-testid="notify-whatsapp-btn"
                                >
                                    <MessageCircle className="w-4 h-4 mr-2" />
                                    {notifyOrder.client_phone ? `Enviar por WhatsApp a ${notifyOrder.client_phone}` : 'El cliente no tiene teléfono'}
                                </Button>
                                <p className="text-xs text-muted-foreground">Abre WhatsApp con el mensaje listo; solo tocas Enviar.</p>
                            </div>
                            <div className="space-y-2">
                                <Label htmlFor="notify-email">Correo</Label>
                                <div className="flex gap-2">
                                    <Input
                                        id="notify-email"
                                        type="email"
                                        placeholder="correo@cliente.com"
                                        value={notifyEmail}
                                        onChange={(e) => setNotifyEmail(e.target.value)}
                                        data-testid="notify-email-input"
                                    />
                                    <Button
                                        variant="outline"
                                        className="bg-blue-500/10 border-blue-500/30 hover:bg-blue-500/20 text-blue-500"
                                        onClick={notifyByEmail}
                                        disabled={notifySending}
                                        data-testid="notify-email-btn"
                                    >
                                        {notifySending ? <Loader2 className="w-4 h-4 animate-spin" /> : <><Mail className="w-4 h-4 mr-2" />Enviar</>}
                                    </Button>
                                </div>
                                <p className="text-xs text-muted-foreground">Le llega el correo de confirmación con el código QR de la cita.</p>
                            </div>
                        </div>
                    )}
                </DialogContent>
            </Dialog>

            {/* Dialog Reasignar Cita */}
            <Dialog open={!!rescheduleOrder} onOpenChange={(v) => !v && closeReschedule()}>
                <DialogContent className="max-w-lg max-h-[90vh] overflow-y-auto">
                    <DialogHeader>
                        <DialogTitle className="flex items-center gap-2">
                            <CalendarClock className="w-5 h-5 text-cyan-400" />
                            Reagendar cita
                        </DialogTitle>
                        <DialogDescription asChild>
                            {rescheduleOrder ? (
                                <div className="pt-1 space-y-1">
                                    <div className="flex items-center gap-2 flex-wrap">
                                        <PlateBadge plate={rescheduleOrder.plate} size="md" />
                                        <span className="text-sm">{rescheduleOrder.client_name}</span>
                                    </div>
                                    <p className="text-xs text-muted-foreground">
                                        Actual: <b>{rescheduleOrder.date}</b> · <b className="text-cyan-400">{rescheduleOrder.scheduled_time || rescheduleOrder.time_slot}</b>
                                    </p>
                                </div>
                            ) : <span />}
                        </DialogDescription>
                    </DialogHeader>
                    <div className="space-y-4">
                        <div>
                            <Label>Nueva Fecha *</Label>
                            <div className="flex justify-center border rounded-lg p-2 overflow-x-auto">
                                <Calendar
                                    mode="single"
                                    selected={rsDate}
                                    onSelect={handleRsDateChange}
                                    locale={es}
                                    disabled={disabledDays}
                                    className="rounded-md"
                                />
                            </div>
                            <p className="text-xs text-muted-foreground text-center mt-1">
                                Nueva fecha: <b className="text-cyan-400">{format(rsDate, "EEEE, d 'de' MMMM yyyy", { locale: es })}</b>
                            </p>
                        </div>

                        <div>
                            <Label className="flex items-center gap-1"><Clock className="w-3 h-3" /> Nueva Franja *</Label>
                            <div className="grid grid-cols-1 gap-2 mt-1">
                                {rescheduleOrder?.is_postventa && (
                                    <p className="text-xs text-muted-foreground" data-testid="rs-pv-rule">
                                        Postventa: máximo 2 citas por franja, de lunes a viernes.
                                        {rsSlotsAvailability && !rsSlotsAvailability.is_open && <span className="block text-red-400">{rsSlotsAvailability.message}</span>}
                                    </p>
                                )}
                                {!rescheduleOrder?.is_postventa && (
                                <button
                                    type="button"
                                    onClick={() => setRsSlot('prioridad')}
                                    className={`p-2 rounded-lg border text-left text-sm transition-all ${
                                        rsSlot === 'prioridad'
                                            ? 'border-amber-500 bg-amber-500/10 text-amber-400'
                                            : 'border-border hover:border-amber-500/50'
                                    }`}
                                    data-testid="rs-slot-prioridad"
                                >
                                    ⚡ <b>Prioridad</b> · se agenda inmediatamente (sin franja)
                                </button>
                                )}
                                {(rsSlotsAvailability?.slots || []).map(slot => (
                                    <button
                                        key={slot.id}
                                        type="button"
                                        onClick={() => setRsSlot(slot.id)}
                                        disabled={slot.remaining <= 0}
                                        className={`p-2 rounded-lg border text-left text-sm transition-all ${
                                            rsSlot === slot.id
                                                ? 'border-cyan-500 bg-cyan-500/10 text-cyan-400'
                                                : slot.remaining <= 0
                                                ? 'border-muted bg-muted/30 opacity-50 cursor-not-allowed'
                                                : 'border-border hover:border-cyan-500/50'
                                        }`}
                                        data-testid={`rs-slot-${slot.id}`}
                                    >
                                        <div className="flex justify-between items-center">
                                            <span><b>{slot.label}</b></span>
                                            <span className={`text-xs ${slot.remaining <= 0 ? 'text-red-400' : 'text-muted-foreground'}`}>
                                                {slot.remaining <= 0 ? 'Sin cupos' : `${slot.remaining} cupo(s)`}
                                            </span>
                                        </div>
                                        <p className="text-[11px] text-muted-foreground mt-0.5">{slot.start} - {slot.end}</p>
                                    </button>
                                ))}
                            </div>
                        </div>

                        <div>
                            <Label className="text-xs">Motivo (opcional)</Label>
                            <Textarea
                                value={rsReason}
                                onChange={(e) => setRsReason(e.target.value)}
                                placeholder="Ej: Cliente llamó a posponer, urgencia familiar..."
                                rows={2}
                                data-testid="rs-reason-input"
                            />
                        </div>

                        <div className="p-3 rounded-lg border border-amber-500/30 bg-amber-500/5">
                            <Label className="flex items-center gap-1 text-amber-400">
                                <Lock className="w-4 h-4" />
                                PIN del Coordinador o del Asesor *
                            </Label>
                            <Input
                                type="password"
                                inputMode="numeric"
                                autoComplete="off"
                                maxLength={5}
                                value={rsPassword}
                                onChange={(e) => setRsPassword(e.target.value.replace(/\D/g, '').slice(0, 5))}
                                placeholder="••••"
                                className="mt-2 font-mono text-xl tracking-[0.5em] text-center h-12"
                                data-testid="rs-password-input"
                            />
                            <p className="text-[11px] text-muted-foreground mt-1">
                                Lo autoriza un coordinador o un asesor con su PIN personal de 5 dígitos.
                            </p>
                        </div>

                        <Button
                            onClick={submitReschedule}
                            disabled={rsLoading || !rsSlot || rsPassword.length < 4}
                            className="w-full brand-glow"
                            data-testid="rs-confirm-btn"
                        >
                            {rsLoading ? (
                                <><div className="animate-spin rounded-full h-4 w-4 border-b-2 border-white mr-2" /> Reagendando...</>
                            ) : (
                                <><CalendarClock className="w-4 h-4 mr-2" /> Reagendar y enviar correo</>
                            )}
                        </Button>
                    </div>
                </DialogContent>
            </Dialog>
        </div>
    );
};

export default Appointments;

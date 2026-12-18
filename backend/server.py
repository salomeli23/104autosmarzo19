from fastapi import FastAPI, APIRouter, HTTPException, Depends, status, UploadFile, File, BackgroundTasks
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from fastapi import Request, Response as FastAPIResponse
from bson import Binary as BsonBinary
from dotenv import load_dotenv
from starlette.middleware.cors import CORSMiddleware
from motor.motor_asyncio import AsyncIOMotorClient
from pymongo import ReturnDocument
import json
import os
import logging
from pathlib import Path
from pydantic import BaseModel, Field, EmailStr
from typing import List, Optional, Dict, Any, Tuple
import uuid
from datetime import datetime, timezone, timedelta
import jwt
import bcrypt
from enum import Enum
import random
import string
import qrcode
import base64
from io import BytesIO
import asyncio
import resend
import sms
import re
from reports import (CHARGE_LABELS, METHOD_LABELS, PAYMENT_STATUS_LABELS, STATUS_LABELS, build_workbook,
                     local_dt, range_bounds, summarize)
from installer_rates import claim_label, compute_advisor_commission, compute_installer_charge, rates_table
from pdf_utils import build_ingreso_receipt, build_payment_statement, build_mock_invoice, build_exit_certificate, build_retention_certificate, PAYMENT_METHOD_LABELS
import callbell
from cutting_catalog import (CAR_AVERAGES, MATERIALS_CATALOG, ROLLS_LIST, CUTTING_REFERENCE_GROUPS,
                             DEFAULT_ROLL_METERS, lookup_car_average)
from email_templates import (
    build_appointment_confirmation_html,
    build_ingreso_html,
    build_invoice_html,
    qr_attachment,
    qr_png_bytes,
    appointment_qr_attachments,
    public_qr_url,
    brand_attachments,
)

ROOT_DIR = Path(__file__).parent
load_dotenv(ROOT_DIR / '.env')

# MongoDB connection
mongo_url = os.environ['MONGO_URL']
client = AsyncIOMotorClient(mongo_url)
db = client[os.environ['DB_NAME']]

# JWT Configuration
JWT_SECRET = os.environ.get('JWT_SECRET', 'polarizadosya-secret-key-2024')
JWT_ALGORITHM = "HS256"
JWT_EXPIRATION_HOURS = 24

# Resend Configuration
RESEND_API_KEY = os.environ.get('RESEND_API_KEY', '')
SENDER_EMAIL = os.environ.get('SENDER_EMAIL', 'onboarding@resend.dev')
if RESEND_API_KEY:
    resend.api_key = RESEND_API_KEY

# Create the main app
app = FastAPI(title="Polarizados Manager API")
api_router = APIRouter(prefix="/api")
security = HTTPBearer()

# Configure logging
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(name)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

# ==================== ENUMS ====================
class UserRole(str, Enum):
    ADMIN = "admin"
    ASESOR = "asesor"
    COORDINADOR = "coordinador"
    TECNICO = "tecnico"
    FACTURACION = "facturacion"
    CORTE = "corte"  # Nuevo rol para corte de piezas
    ACCESORIOS = "accesorios"  # Despacha accesorios del inventario al técnico instalador
    CALIDAD = "calidad"  # Control de calidad después de la instalación
    SEGURIDAD = "seguridad"  # Jefe de seguridad: recibe el certificado de salida y controla la portería
    LIQUIDACIONES = "liquidaciones"  # Coordinador de liquidaciones: aprueba y paga los cobros de los técnicos
    GERENCIA = "gerencia"  # Gerencia: revisa todos los pagos y confirma los comprobantes
    SUBADMIN = "subadmin"  # Administrador operativo: como el administrador, menos usuarios, seguridad e integraciones

class ServiceType(str, Enum):
    POLARIZADO = "polarizado"
    NANOCERAMICA = "nanoceramica"
    AUTOBAHN_BLACK = "autobahn_black"
    ULTRASECURE = "ultrasecure"

class OrderStatus(str, Enum):
    AGENDADO = "agendado"
    INGRESADO = "ingresado"
    EN_CORTE = "en_corte"  # Nuevo estado para corte de piezas
    EN_REVISION = "en_revision"
    ASIGNADO = "asignado"
    EN_PROCESO = "en_proceso"
    EN_CALIDAD = "en_calidad"  # Instalación terminada, en control de calidad
    SERVICIO_COMPLETADO = "servicio_completado"
    TERMINADO_FALTA_PAGO = "terminado_falta_pago"
    TERMINADO_PAGADO = "terminado_pagado"
    ENTREGADO = "entregado"
    DESISTIMIENTO = "desistimiento"

class AlertType(str, Enum):
    NUEVO_INGRESO = "nuevo_ingreso"
    NUEVO_CORTE = "nuevo_corte"  # Alerta para área de corte
    CORTE_COMPLETADO = "corte_completado"  # Corte terminado
    SERVICIO_ASIGNADO = "servicio_asignado"
    SERVICIO_COMPLETADO = "servicio_completado"
    PENDIENTE_FACTURACION = "pendiente_facturacion"
    TIEMPO_EXCEDIDO = "tiempo_excedido"
    DESISTIMIENTO = "desistimiento"
    SOLICITUD_ACCESORIOS = "solicitud_accesorios"  # Pedido de accesorios por despachar
    ACCESORIOS_ENTREGADOS = "accesorios_entregados"  # Accesorios entregados al técnico
    MEDIDAS_TECNICO = "medidas_tecnico"  # El técnico confirmó las medidas para corte
    MATERIAL_ENTREGADO = "material_entregado"  # Corte entregó el material al técnico
    CONTROL_CALIDAD = "control_calidad"  # Vehículo listo para revisión de calidad
    CALIDAD_RECHAZADA = "calidad_rechazada"  # Calidad devolvió el vehículo a instalación
    LISTO_ENTREGA = "listo_entrega"  # Calidad aprobada: listo para entrega
    CERTIFICADO_SALIDA = "certificado_salida"  # Certificado de salida emitido
    COBRO_TECNICO = "cobro_tecnico"  # Un técnico pidió el cobro de un servicio terminado
    COBRO_REVISADO = "cobro_revisado"  # Liquidaciones aprobó, rechazó o pagó el cobro
    COMISION_ASESOR = "comision_asesor"  # Un asesor pidió el cobro de su comisión
    COMPROBANTE_PAGO = "comprobante_pago"  # Gerencia confirmó o rechazó el comprobante de un pago
    ROLLO_BAJO = "rollo_bajo"  # Al rollo le quedan 5 m o 3 m
    ROLLO_AGOTADO = "rollo_agotado"  # El rollo se acabó (o quedó en negativo por el corte extradimensional) y se dio de baja
    ROLLO_FALTANTE = "rollo_faltante"  # La referencia se quedó sin rollos disponibles
    CORTE_PPF_ADICIONAL = "corte_ppf_adicional"  # Corte de PPF adicional aprobado con PIN de coordinador
    MATERIAL_ENCIMA = "material_encima"  # El material va encima de un vidrio que ya tiene material o es de otro color
    CITA_CALLBELL = "cita_callbell"  # Cita creada desde un lead de Callbell (o lead al que le faltan datos)

# ==================== HELPERS ====================
def generate_order_code():
    """Generate unique 8-character order code"""
    return ''.join(random.choices(string.ascii_uppercase + string.digits, k=8))

def generate_qr_code(data: str) -> str:
    """Generate QR code as base64 string"""
    qr = qrcode.QRCode(version=1, box_size=10, border=5)
    qr.add_data(data)
    qr.make(fit=True)
    img = qr.make_image(fill_color="black", back_color="white")
    buffer = BytesIO()
    img.save(buffer, format='PNG')
    buffer.seek(0)
    return base64.b64encode(buffer.getvalue()).decode()

def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode('utf-8'), bcrypt.gensalt()).decode('utf-8')

def verify_password(password: str, hashed: str) -> bool:
    return bcrypt.checkpw(password.encode('utf-8'), hashed.encode('utf-8'))

def create_token(user_id: str, email: str, role: str, pin_ok: bool = False) -> str:
    """pin_ok: la sesión ya confirmó el PIN personal (sin eso solo se puede confirmar o crear el PIN)."""
    payload = {
        "user_id": user_id,
        "email": email,
        "role": role,
        "pin_ok": bool(pin_ok),
        "exp": datetime.now(timezone.utc) + timedelta(hours=JWT_EXPIRATION_HOURS)
    }
    return jwt.encode(payload, JWT_SECRET, algorithm=JWT_ALGORITHM)

SESSION_PIN_REQUIRED = "PIN_REQUERIDO"  # el frontend lo usa para mostrar la pantalla del PIN


async def _user_from_token(credentials: HTTPAuthorizationCredentials) -> dict:
    try:
        payload = jwt.decode(credentials.credentials, JWT_SECRET, algorithms=[JWT_ALGORITHM])
    except jwt.ExpiredSignatureError:
        raise HTTPException(status_code=401, detail="Token expirado")
    except jwt.InvalidTokenError:
        raise HTTPException(status_code=401, detail="Token inválido")
    user = await db.users.find_one({"id": payload["user_id"]}, {"_id": 0})
    if not user:
        raise HTTPException(status_code=401, detail="Usuario no encontrado")
    user["_pin_ok"] = bool(payload.get("pin_ok"))
    return user


async def get_session_user(credentials: HTTPAuthorizationCredentials = Depends(security)):
    """Usuario de la sesión aunque todavía no haya confirmado su PIN (para /auth/me y para confirmar o crear el PIN)."""
    return await _user_from_token(credentials)


async def get_current_user(credentials: HTTPAuthorizationCredentials = Depends(security)):
    """Toda sesión debe confirmar el PIN personal después de entrar; sin eso no se puede usar la app."""
    user = await _user_from_token(credentials)
    if not user["_pin_ok"] or _pin_setup_required(user):
        raise HTTPException(status_code=403, detail=SESSION_PIN_REQUIRED)
    return user

def require_roles(allowed_roles: List[UserRole], strict: bool = False):
    """strict=True: solo esos roles. Si no, donde entra el administrador también entra el administrador operativo."""
    allowed = {r.value for r in allowed_roles}
    if not strict and UserRole.ADMIN.value in allowed:
        allowed.add(UserRole.SUBADMIN.value)

    async def role_checker(current_user: dict = Depends(get_current_user)):
        if current_user["role"] not in allowed:
            raise HTTPException(status_code=403, detail="Acceso denegado")
        return current_user
    return role_checker

async def create_alert(recipient_role: str, alert_type: AlertType, title: str, message: str, order_id: str = None,
                       extra: Optional[Dict[str, Any]] = None):
    """Create alert for users with specific role. extra: datos adicionales (p. ej. rollo, metros, severidad)."""
    users = await db.users.find({"role": recipient_role}, {"_id": 0}).to_list(100)
    for user in users:
        alert_doc = {
            "id": str(uuid.uuid4()),
            "recipient_id": user["id"],
            "alert_type": alert_type.value,
            "title": title,
            "message": message,
            "order_id": order_id,
            "read": False,
            "created_at": datetime.now(timezone.utc).isoformat(),
            **(extra or {}),
        }
        await db.alerts.insert_one(alert_doc)

def _cop(value) -> str:
    """Pesos colombianos con punto de miles: $500.000"""
    return "$" + f"{float(value or 0):,.0f}".replace(",", ".")

def _quality_entry_fields(now: str) -> dict:
    """Campos al terminar la instalación: el vehículo pasa a control de calidad."""
    return {
        "status": OrderStatus.EN_CALIDAD.value,
        "quality_required": True,
        "quality_status": "pendiente",
        "quality_sent_at": now,
    }

async def _notify_quality(order: dict):
    """Avisa a Calidad y al coordinador que el vehículo está listo para revisión (con alerta si no ha pagado)."""
    pay = _payment_status(order)
    pay_txt = " · ⚠ El cliente NO ha pagado" if pay == "pending" else " · ⚠ Pago parcial" if pay == "partial" else ""
    msg = f"Vehículo {order.get('plate')} - {order.get('client_name')} terminó instalación{pay_txt}"
    for role in (UserRole.CALIDAD.value, UserRole.COORDINADOR.value):
        await create_alert(role, AlertType.CONTROL_CALIDAD, "Vehículo listo para control de calidad", msg, order.get("id"))

async def log_order_history(order_id: str, action: str, old_status: str, new_status: str, user_id: str, user_name: str, details: dict = None):
    """Log order status change for traceability"""
    history_doc = {
        "id": str(uuid.uuid4()),
        "order_id": order_id,
        "action": action,
        "old_status": old_status,
        "new_status": new_status,
        "changed_by_id": user_id,
        "changed_by_name": user_name,
        "details": details or {},
        "created_at": datetime.now(timezone.utc).isoformat()
    }
    await db.order_history.insert_one(history_doc)

# Valid state transitions
VALID_TRANSITIONS = {
    "agendado": ["ingresado", "desistimiento"],
    "ingresado": ["en_revision", "desistimiento"],
    "en_revision": ["asignado", "desistimiento"],
    "asignado": ["en_proceso", "desistimiento"],
    "en_proceso": ["en_calidad", "servicio_completado", "desistimiento"],
    "en_calidad": ["servicio_completado", "terminado_pagado", "en_proceso", "desistimiento"],
    "servicio_completado": ["terminado_pagado", "terminado_falta_pago"],
    "terminado_pagado": ["entregado"],
    "terminado_falta_pago": ["terminado_pagado", "entregado"],
    "entregado": [],
    "desistimiento": [],
}

def validate_transition(current_status: str, new_status: str) -> bool:
    """Validate if status transition is allowed"""
    allowed = VALID_TRANSITIONS.get(current_status, [])
    return new_status in allowed

# ==================== MODELS ====================
class UserCreate(BaseModel):
    email: Optional[EmailStr] = None   # opcional si tiene nombre de usuario
    username: Optional[str] = None     # para entrar sin correo (ej. "frankn")
    password: str
    name: str
    role: UserRole = UserRole.ASESOR
    phone: Optional[str] = None
    pin: Optional[str] = None  # técnicos: PIN de 4 dígitos para el ingreso rápido
    entry_id: Optional[str] = None  # técnicos: ID de entrada de 10 dígitos (se usa con el PIN)

class UserLogin(BaseModel):
    email: str      # correo o nombre de usuario
    password: str

class UserResponse(BaseModel):
    id: str
    email: str
    name: str
    role: UserRole
    phone: Optional[str] = None
    sede_id: Optional[str] = None
    sede_nombre: Optional[str] = None
    tecnico_roles: List[str] = []  # roles funcionales del técnico
    has_pin: bool = False  # el técnico puede ingresar con PIN
    entry_id: Optional[str] = None  # ID de entrada del técnico (solo lo ve el administrador)
    must_change_password: bool = False  # cuenta creada con contraseña temporal: la cambia al entrar
    pin_required: bool = False        # la sesión todavía debe confirmar el PIN personal
    pin_setup_required: bool = False  # debe crear su PIN de 5 dígitos (no tiene, o tiene uno de 4)
    username: Optional[str] = None  # nombre de usuario para entrar (opcional)
    created_at: str

class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserResponse

# Order/Cita Models
class ServiceItem(BaseModel):
    service: str  # Ahora acepta cualquier servicio del catálogo
    price: float
    description: Optional[str] = None
    parts: Optional[List[str]] = None  # Partes del vehículo para polarizado (panoramico, luneta, etc.)
    part_percentages: Optional[Dict[str, str]] = None  # {part_id: '35%', ...} para polarizado/ultrasecure
    # PPF-specific (Full Body o Partes)
    ppf_scope: Optional[str] = None  # 'full' | 'partes'
    ppf_parts_description: Optional[str] = None  # texto libre describiendo las partes
    ppf_finish: Optional[str] = None  # 'brillante' | 'mate'
    ppf_color: Optional[str] = None  # color escrito por el asesor
    ppf_zones: Optional[List[str]] = None  # ['interior', 'exterior'] (solo plan partes)
    ppf_parts: Optional[List[str]] = None  # ['Bomper', 'Capot', ...] (solo plan partes)
    # Extras aplicados a este servicio (id de service_extras y precio congelado al momento)
    extras: Optional[List[Dict[str, Any]]] = None  # [{id, nombre, price}]
    # Solo en postventa: el servicio se marca sin pago (valor 0)
    no_charge: Optional[bool] = None
    # Ultrasecure: película de polarizado elegida y precio sugerido de la tabla (el precio final es editable)
    film: Optional[str] = None
    film_label: Optional[str] = None
    list_price: Optional[float] = None
    # Descuento de este ítem, antes de IVA: 'percentage' | 'fixed' y su valor; discount es el monto calculado
    discount_type: Optional[str] = None
    discount_value: Optional[float] = None
    discount: Optional[float] = None

class OrderCreate(BaseModel):
    client_name: str
    client_phone: str
    client_email: Optional[EmailStr] = None
    client_cedula: Optional[str] = None
    plate: str = ""
    sin_placa: Optional[bool] = False  # auto nuevo sin placa: se le asigna una placa provisional (SP0001…)
    brand: str
    model: str
    year: Optional[int] = None
    color: Optional[str] = None
    date: str
    time_slot: str
    services: List[ServiceItem]
    negotiated_value: float
    notes: Optional[str] = None
    confirmation_pin: Optional[str] = None
    # Cita por prioridad (sin validar franja)
    is_priority: Optional[bool] = False
    authorization_code: Optional[str] = None
    priority_reason: Optional[str] = None
    # Código de descuento (opcional)
    discount_code: Optional[str] = None
    # Lead de Callbell que se está agendando (queda enlazado a la cita)
    callbell_uuid: Optional[str] = None
    # Postventa / Garantía
    is_postventa: Optional[bool] = False
    postventa_type: Optional[str] = None  # 'garantia' | 'postventa'
    postventa_motivo: Optional[str] = None
    original_order_id: Optional[str] = None

class OrderResponse(BaseModel):
    id: str
    order_code: str
    qr_code: str
    client_name: str
    client_phone: str
    client_email: Optional[str] = None
    client_cedula: Optional[str] = None
    plate: str
    sin_placa: Optional[bool] = False  # placa provisional (auto nuevo); se cambia por la real
    brand: str
    model: str
    year: Optional[int] = None
    color: Optional[str] = None
    date: str
    time_slot: str
    scheduled_time: Optional[str] = None  # Hora específica de la cita (HH:MM)
    services: List[dict]
    negotiated_value: float
    final_value: Optional[float] = None
    status: str
    notes: Optional[str] = None
    # Ingreso data
    signature_url: Optional[str] = None
    risk_agreement_accepted: bool = False
    ingreso_at: Optional[str] = None
    # Revision 360 data
    inspection_photos: List[str] = []
    inspection_video_url: Optional[str] = None
    inspection_notes: Optional[str] = None
    inspection_at: Optional[str] = None
    # Assignment data
    assigned_technician_id: Optional[str] = None
    assigned_technician_name: Optional[str] = None
    assigned_technician_2_id: Optional[str] = None  # técnico de apoyo
    assigned_technician_2_name: Optional[str] = None
    assigned_technicians: Optional[List[Dict[str, Any]]] = None  # hasta 6: [{id, name, services}]
    service_time_minutes: Optional[int] = None
    assigned_at: Optional[str] = None
    # Service data
    service_started_at: Optional[str] = None
    service_completed_at: Optional[str] = None
    technician_notes: Optional[str] = None
    service_completion_notes: Optional[str] = None
    service_completion_photos: List[str] = []
    # Facturacion data
    payment_method: Optional[str] = None
    payment_reference: Optional[str] = None
    discount_code: Optional[str] = None
    discount_amount: Optional[float] = None
    discount_type: Optional[str] = None  # 'percentage' | 'fixed'
    discount_value: Optional[float] = None
    discount_applied_at: Optional[str] = None
    discount_applied_stage: Optional[str] = None  # 'appointment' | 'checkin'
    items_discount_amount: Optional[float] = None  # suma de descuentos por ítem (antes de IVA)
    vehicle_type: Optional[str] = None  # 'auto' | 'camioneta' (check-in)
    over_existing_film: Optional[bool] = None  # material encima de un vidrio con material o de otro color
    over_existing_film_note: Optional[str] = None
    ppf_approval: Optional[Dict[str, Any]] = None  # aprobación del coordinador del corte de PPF
    extra_ppf_cuts: Optional[List[Dict[str, Any]]] = None  # cortes de PPF adicionales aprobados con PIN de coordinador
    queue_ranks: Optional[Dict[str, int]] = None  # {técnico: posición} que definió el coordinador en Priorizar
    source: Optional[str] = None  # 'callbell' si la cita llegó del bot
    callbell_uuid: Optional[str] = None
    callbell_href: Optional[str] = None
    callbell_attended_by: Optional[str] = None   # asesor que atendió el chat en Callbell
    callbell_assigned_name: Optional[str] = None # asesor asignado al contacto en Callbell
    paid_at: Optional[str] = None
    # Entrega data
    delivery_photo_url: Optional[str] = None
    delivered_at: Optional[str] = None
    # Cutting data
    cutting_status: Optional[str] = None
    tech_measurements: Optional[Dict[str, Any]] = None  # medidas sugeridas por el técnico
    material_delivered_at: Optional[str] = None
    material_delivered_by_name: Optional[str] = None
    cutting_started_at: Optional[str] = None
    cutting_completed_at: Optional[str] = None
    cutting_measurements: Optional[str] = None
    cutting_notes: Optional[str] = None
    cutting_part_measurements: Optional[Dict[str, str]] = None  # {part_id: "120x60 cm"}
    cutting_part_materials: Optional[Dict[str, Dict[str, Any]]] = None  # {part_id: {tipo_rollo, inventory_item_id}}
    ppf_vehicle_serial: Optional[str] = None
    ppf_vehicle_model: Optional[str] = None
    # Bahia data
    bahia_id: Optional[str] = None
    bahia_name: Optional[str] = None
    # Vehicle profile photo (taken at check-in)
    profile_photo_url: Optional[str] = None
    payment_method: Optional[str] = None
    requires_invoice: Optional[bool] = None
    # Pre-assignment (Autos por Asignar): técnico asignado antes de corte
    pre_assigned_technician_id: Optional[str] = None
    pre_assigned_technician_name: Optional[str] = None
    pre_assigned_at: Optional[str] = None
    # Route slots (Hoja de Ruta)
    route_slots: Optional[List[Dict[str, Any]]] = None
    route_rule_id: Optional[str] = None
    route_rule_name: Optional[str] = None
    amount_paid: Optional[float] = None  # facturación acumulada
    # Cita por prioridad
    is_priority: Optional[bool] = False
    priority_reason: Optional[str] = None
    # Check-in priorizado (entrada inmediata autorizada por coordinador o administrador)
    checkin_prioritized: Optional[bool] = False
    checkin_prioritized_by_name: Optional[str] = None
    checkin_prioritized_reason: Optional[str] = None
    # Reagendación
    rescheduled_at: Optional[str] = None
    rescheduled_by: Optional[str] = None
    reschedule_count: Optional[int] = 0
    # Postventa / Garantía
    is_postventa: Optional[bool] = False
    postventa_type: Optional[str] = None  # 'garantia' | 'postventa'
    postventa_motivo: Optional[str] = None
    original_order_id: Optional[str] = None
    # Metadata
    created_by: str
    created_by_name: Optional[str] = None
    # Asesor que realizó el check-in
    checkin_by_id: Optional[str] = None
    checkin_by_name: Optional[str] = None
    signed_order_pdf_url: Optional[str] = None
    # Última actualización de servicios/valores (botón "Actualizar orden")
    last_updated_at: Optional[str] = None
    last_updated_by_name: Optional[str] = None
    accessory_status: Optional[str] = None  # pendiente | despachado | entregado
    # Control de calidad y certificado de salida
    quality_required: Optional[bool] = None
    quality_status: Optional[str] = None  # pendiente | aprobado | rechazado
    quality_sent_at: Optional[str] = None
    quality_checked_at: Optional[str] = None
    quality_by_name: Optional[str] = None
    quality_notes: Optional[str] = None
    quality_answers: Optional[List[Dict[str, Any]]] = None
    quality_photos: Optional[List[str]] = None
    quality_video_url: Optional[str] = None
    quality_rejections: Optional[int] = None
    quality_rating: Optional[int] = None  # calificación de calidad 1-5
    quality_reviews: Optional[List[Dict[str, Any]]] = None  # historial de revisiones de calidad
    installed_services: Optional[List[Dict[str, Any]]] = None  # servicios que el técnico marcó como instalados
    installed_by_name: Optional[str] = None
    exit_certificate: Optional[Dict[str, Any]] = None
    security_exit_at: Optional[str] = None
    security_exit_by_name: Optional[str] = None
    created_by_role: Optional[str] = None
    created_at: str
    updated_at: Optional[str] = None

class CheckInRequest(BaseModel):
    order_code: str

class IngresoApproval(BaseModel):
    order_id: str
    services: List[ServiceItem]
    final_value: float
    signature_url: str
    cedula_number: str
    risk_agreement_accepted: bool = False
    profile_photo_url: Optional[str] = None  # foto frontal del vehículo (requerida en /checkin)
    payment_method: Optional[str] = None  # 'efectivo' | 'tarjeta' | 'transferencia' | 'sin_pago' (solo postventa)
    requires_invoice: bool = False  # si True, se añadió IVA 19%
    discount_code: Optional[str] = None  # código de descuento opcional (solo si la orden no tiene uno)
    order_pdf: Optional[str] = None  # PDF de la orden firmada por el cliente (data URI base64)
    # Preguntas al cerrar el check-in (se avisan al técnico y a corte)
    vehicle_type: Optional[str] = None  # 'auto' | 'camioneta'
    over_existing_film: Optional[bool] = None  # ¿el material va encima de un vidrio con material o de otro color?
    over_existing_film_note: Optional[str] = None

class InspectionData(BaseModel):
    order_id: str
    photos: List[str]
    video_url: Optional[str] = None
    notes: Optional[str] = None

class AssignTechnician(BaseModel):
    order_id: str
    technician_id: str
    service_time_minutes: Optional[int] = None


class TechnicianAssignment(BaseModel):
    technician_id: str
    services: List[str] = []  # polarizado | ppf | ultrasecure | accesorios | detailing


class AssignTechnicians(BaseModel):
    technician_ids: List[str] = []  # compatibilidad: solo ids (sin servicio)
    assignments: Optional[List[TechnicianAssignment]] = None  # hasta 6 técnicos con el servicio de cada uno
    service_time_minutes: Optional[int] = None


# Hasta 6 técnicos por vehículo; cada uno se asigna a uno o varios servicios
MAX_TECHNICIANS = 6
TECH_SERVICE_AREAS = {"polarizado": "Polarizado", "ppf": "PPF", "ultrasecure": "Ultrasecure",
                      "accesorios": "Accesorios", "detailing": "Detailing"}


def _order_techs(order: dict) -> List[Dict[str, Any]]:
    """Técnicos de la orden: la lista nueva (hasta 6) o el principal y el de apoyo de las órdenes anteriores."""
    if order.get("assigned_technicians"):
        return order["assigned_technicians"]
    return [{"id": order[k], "name": order.get(n), "services": []}
            for k, n in (("assigned_technician_id", "assigned_technician_name"),
                         ("assigned_technician_2_id", "assigned_technician_2_name")) if order.get(k)]


def _order_tech_ids(order: dict) -> List[str]:
    return [t["id"] for t in _order_techs(order)]


def _techs_label(order: dict, sep: str = " · ") -> str:
    return sep.join(t.get("name") or "" for t in _order_techs(order) if t.get("name"))


def _partners_of(order: dict, uid: str) -> Optional[str]:
    """Los demás técnicos del vehículo (para cobros y el historial del técnico)."""
    others = [t.get("name") for t in _order_techs(order) if t["id"] != uid and t.get("name")]
    return ", ".join(others) or None

class TechnicianReport(BaseModel):
    order_id: str
    notes: str
    completion_photos: Optional[List[str]] = None  # base64 data URLs, mín. 5 y máx. 10
    installed_services: Optional[List[int]] = None  # posiciones de order.services que el técnico instaló

MIN_COMPLETION_PHOTOS = 5

def _service_label(svc) -> str:
    if isinstance(svc, dict):
        return svc.get("description") or svc.get("service") or "Servicio"
    return str(svc)

class PaymentApproval(BaseModel):
    order_id: str
    payment_method: str
    payment_reference: Optional[str] = None
    discount_code: Optional[str] = None
    discount_amount: Optional[float] = None

class DeliveryConfirmation(BaseModel):
    order_id: str
    delivery_photo_url: str

class AlertResponse(BaseModel):
    id: str
    alert_type: str
    title: str
    message: str
    order_id: Optional[str] = None
    read: bool
    created_at: str
    # Alertas de rollos
    category: Optional[str] = None  # 'rollos'
    severity: Optional[str] = None  # 'warning' | 'high' | 'critical'
    inventory_item_id: Optional[str] = None
    rollo_codigo: Optional[str] = None
    tipo_rollo: Optional[str] = None
    metros_restantes: Optional[float] = None

class NotificationRequest(BaseModel):
    order_id: str
    send_whatsapp: bool = False
    send_email: bool = False
    phone: Optional[str] = None
    email: Optional[EmailStr] = None

# ==================== DISCOUNT CODES ====================
DISCOUNT_ADMIN_PASSWORD = os.environ.get('DISCOUNT_ADMIN_PASSWORD', '')

class DiscountCodeCreate(BaseModel):
    code: str
    discount_type: str  # 'percentage' | 'fixed'
    discount_value: float
    expires_at: Optional[str] = None  # ISO date 'YYYY-MM-DD'
    active: bool = True
    admin_password: str
    notes: Optional[str] = None
    kind: str = "codigo"  # 'cupon' | 'codigo'
    max_uses: Optional[int] = None  # None = usos ilimitados

class DiscountCodeUpdate(BaseModel):
    discount_type: Optional[str] = None
    discount_value: Optional[float] = None
    expires_at: Optional[str] = None
    active: Optional[bool] = None
    notes: Optional[str] = None
    kind: Optional[str] = None
    max_uses: Optional[int] = None  # 0 = quitar el límite
    admin_password: str

DISCOUNT_KINDS = ("cupon", "codigo")

def _is_discount_exhausted(doc: dict) -> bool:
    limit = (doc or {}).get("max_uses")
    return bool(limit) and int((doc or {}).get("usage_count") or 0) >= int(limit)

class DiscountAdminAuth(BaseModel):
    admin_password: str

def _normalize_code(code: str) -> str:
    return (code or "").strip().upper()

def _is_discount_expired(doc: dict) -> bool:
    exp = (doc or {}).get("expires_at")
    if not exp:
        return False
    try:
        # Format YYYY-MM-DD => expired al terminar ese día
        exp_date = datetime.strptime(exp, "%Y-%m-%d").date()
        today = get_colombia_time().date()
        return today > exp_date
    except Exception:
        return False

def _compute_discount_amount(subtotal: float, dtype: str, dvalue: float) -> float:
    """Devuelve el monto absoluto a descontar (nunca mayor al subtotal)."""
    try:
        subtotal = float(subtotal or 0)
        dvalue = float(dvalue or 0)
    except Exception:
        return 0.0
    if subtotal <= 0 or dvalue <= 0:
        return 0.0
    if (dtype or "").lower() == "percentage":
        return round(min(subtotal * dvalue / 100.0, subtotal), 2)
    return round(min(dvalue, subtotal), 2)


PERCENTAGE_SERVICE_KEYS = ("polarizado", "ultrasecure", "nanooptik", "huperoptik", "black_ceramic", "ultraoptik",
                           "ceramic_i3", "spectra", "edge", "micras")


PART_NAMES = {"panoramico": "Panorámico", "vidrio_copiloto": "Vidrio Copiloto", "vidrio_piloto": "Vidrio Piloto",
              "vidrio_trasero_piloto": "Vidrio Trasero Piloto", "vidrio_trasero_copiloto": "Vidrio Trasero Copiloto",
              "vidrio_trasero": "Vidrio Trasero", "luneta": "Luneta / Trasero", "sunroof": "Sunroof", "custodias": "Custodias"}


def _requires_percentage(svc) -> bool:
    """Polarizado / ultrasecure: cada vidrio lleva su porcentaje (opacidad). El sunroof adicional va aparte."""
    sid = (svc.service or "").lower()
    if "sunroof" in sid or "ppf" in sid:
        return False
    text = f"{sid} {(svc.description or '').lower()}"
    return any(k in text for k in PERCENTAGE_SERVICE_KEYS)


def _apply_item_discounts(services) -> float:
    """Descuento por ítem: se calcula sobre el valor del servicio + sus extras (sin IVA) y queda guardado
    en cada servicio. Devuelve la suma de los descuentos de los ítems."""
    total = 0.0
    for s in services:
        dtype = (s.discount_type or "").lower()
        amount = 0
        if dtype in ("percentage", "fixed") and not s.no_charge and float(s.discount_value or 0) > 0:
            line = float(s.price or 0) + sum(float((e or {}).get("price") or 0) for e in (s.extras or []))
            amount = _round_peso(_compute_discount_amount(line, dtype, s.discount_value))
        if amount:
            s.discount_type, s.discount = dtype, amount
        else:
            s.discount_type = s.discount_value = s.discount = None
        total += amount
    return total


def _price_with_discount_and_iva(base: float, dtype: Optional[str], dvalue: Optional[float], with_iva: bool,
                                 items_discount: float = 0) -> Dict[str, float]:
    """Valor de la orden: los descuentos (primero los de cada ítem, luego el código) se aplican sobre la base
    sin IVA, y el IVA 19% sobre lo que queda. Es el mismo cálculo que muestran el check-in y el PDF. Redondeo al peso."""
    base = float(base or 0)
    after_items = max(base - float(items_discount or 0), 0)
    discount = _round_peso(_compute_discount_amount(after_items, dtype, dvalue)) if dtype else 0
    tax_base = max(after_items - discount, 0)
    iva = _round_peso(tax_base * IVA_RATE) if with_iva else 0
    return {"base": base, "items_discount": float(items_discount or 0), "discount": discount,
            "tax_base": tax_base, "iva": iva, "total": tax_base + iva}

async def _resolve_discount_code(code: str) -> Optional[dict]:
    """Busca un código activo y vigente. Devuelve el documento o None."""
    norm = _normalize_code(code)
    if not norm:
        return None
    doc = await db.discount_codes.find_one({"code": norm}, {"_id": 0})
    if not doc:
        return None
    if not doc.get("active", True):
        return None
    if _is_discount_expired(doc):
        return None
    if _is_discount_exhausted(doc):
        return None
    return doc

# ==================== AUTH ENDPOINTS ====================
# ==================== INGRESO DE TÉCNICOS: ID DE ENTRADA + PIN ====================
PIN_MAX_FAILS = 5
PIN_LOCK_MINUTES = 5
# Límite por dirección IP para que no se prueben IDs al azar
IP_MAX_FAILS = 20
IP_WINDOW_MINUTES = 15
_pin_ip_fails: Dict[str, List[datetime]] = {}


PIN_LENGTH = 5  # PIN personal de 5 dígitos: para entrar y para las aprobaciones dentro del flujo
WEAK_PINS = {"12345", "54321", "01234", "43210", "98765", "56789", "11223", "12321"}


def _valid_pin(pin: str) -> str:
    """PIN nuevo: 5 dígitos, sin todos iguales ni consecutivos."""
    pin = (pin or "").strip()
    if not re.fullmatch(r"\d{%d}" % PIN_LENGTH, pin):
        raise HTTPException(status_code=400, detail=f"El PIN debe tener {PIN_LENGTH} dígitos")
    if len(set(pin)) == 1 or pin in WEAK_PINS:
        raise HTTPException(status_code=400, detail="Elige un PIN más seguro (no repetido ni consecutivo)")
    return pin


def _pin_setup_required(user: dict) -> bool:
    """Debe crear su PIN de 5 dígitos: no tiene PIN o el que tiene es de los anteriores (4 dígitos)."""
    return not user.get("pin_hash") or int(user.get("pin_len") or 0) != PIN_LENGTH


async def _check_own_pin(user_id: str, pin: Optional[str], what: str = "confirmar") -> dict:
    """Valida el PIN personal del usuario. 5 fallos lo bloquean 5 minutos (también para entrar)."""
    user = await db.users.find_one({"id": user_id}, {"_id": 0})
    if not user or _pin_setup_required(user):
        raise HTTPException(status_code=400, detail="Primero crea tu PIN de 5 dígitos")
    now = datetime.now(timezone.utc)
    if user.get("pin_locked_until") and datetime.fromisoformat(user["pin_locked_until"]) > now:
        mins = max(1, int((datetime.fromisoformat(user["pin_locked_until"]) - now).total_seconds() // 60) + 1)
        raise HTTPException(status_code=429, detail=f"Demasiados intentos. Intenta de nuevo en {mins} minuto(s)")
    pin = (pin or "").strip()
    if not pin:
        raise HTTPException(status_code=400, detail=f"Escribe tu PIN para {what}")
    if not re.fullmatch(r"\d{4,5}", pin) or not verify_password(pin, user["pin_hash"]):
        fails = int(user.get("pin_fails") or 0) + 1
        if fails >= PIN_MAX_FAILS:
            await db.users.update_one({"id": user_id}, {"$set": {
                "pin_fails": 0, "pin_locked_until": (now + timedelta(minutes=PIN_LOCK_MINUTES)).isoformat()}})
            raise HTTPException(status_code=429, detail=f"Demasiados intentos. Intenta de nuevo en {PIN_LOCK_MINUTES} minutos")
        await db.users.update_one({"id": user_id}, {"$set": {"pin_fails": fails}})
        raise HTTPException(status_code=400, detail=f"PIN incorrecto ({PIN_MAX_FAILS - fails} intento(s) más)")
    if user.get("pin_fails"):
        await db.users.update_one({"id": user_id}, {"$set": {"pin_fails": 0, "pin_locked_until": None}})
    return user


async def _free_entry_id(entry_id: str, user_id: Optional[str] = None) -> str:
    entry_id = (entry_id or "").strip()
    if not re.fullmatch(r"\d{10}", entry_id):
        # Los técnicos que ya tenían un ID de 6 dígitos lo conservan mientras no se les cambie
        legacy = re.fullmatch(r"\d{6}", entry_id) and user_id and await db.users.find_one(
            {"id": user_id, "entry_id": entry_id}, {"_id": 1})
        if not legacy:
            raise HTTPException(status_code=400, detail="El ID de entrada debe tener 10 dígitos")
    other = await db.users.find_one({"entry_id": entry_id, "id": {"$ne": user_id}}, {"_id": 0, "name": 1})
    if other:
        raise HTTPException(status_code=400, detail="Ese ID de entrada ya lo tiene otro técnico")
    return entry_id


def _client_ip(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-for")
    return (fwd.split(",")[0].strip() if fwd else (request.client.host if request.client else "")) or "?"


class PinLogin(BaseModel):
    entry_id: str
    pin: str


class PinUpdate(BaseModel):
    pin: Optional[str] = None  # vacío = quitar el acceso con PIN
    entry_id: Optional[str] = None


@api_router.post("/auth/pin-login", response_model=TokenResponse)
async def pin_login(data: PinLogin, request: Request):
    """Ingreso de técnicos con ID de entrada (10 dígitos; los anteriores de 6 siguen sirviendo) y PIN (4 dígitos).
    5 PIN fallidos bloquean al técnico 5 minutos; 20 fallos desde la misma IP la bloquean 15 minutos."""
    now = datetime.now(timezone.utc)
    ip = _client_ip(request)
    recent = [t for t in _pin_ip_fails.get(ip, []) if t > now - timedelta(minutes=IP_WINDOW_MINUTES)]
    _pin_ip_fails[ip] = recent
    if len(recent) >= IP_MAX_FAILS:
        raise HTTPException(status_code=429, detail="Demasiados intentos. Espera unos minutos e intenta de nuevo")
    entry_id, pin = (data.entry_id or "").strip(), (data.pin or "").strip()
    user = None
    if re.fullmatch(r"\d{10}|\d{6}", entry_id):
        user = await db.users.find_one({"entry_id": entry_id, "role": UserRole.TECNICO.value}, {"_id": 0})
    if user and user.get("pin_locked_until") and datetime.fromisoformat(user["pin_locked_until"]) > now:
        mins = max(1, int((datetime.fromisoformat(user["pin_locked_until"]) - now).total_seconds() // 60) + 1)
        raise HTTPException(status_code=429, detail=f"Demasiados intentos. Intenta de nuevo en {mins} minuto(s)")
    ok = bool(user and user.get("pin_hash") and re.fullmatch(r"\d{4,5}", pin) and verify_password(pin, user["pin_hash"]))
    if not ok:
        _pin_ip_fails[ip].append(now)
        if user:
            fails = int(user.get("pin_fails") or 0) + 1
            upd: Dict[str, Any] = {"pin_fails": fails}
            if fails >= PIN_MAX_FAILS:
                upd = {"pin_fails": 0, "pin_locked_until": (now + timedelta(minutes=PIN_LOCK_MINUTES)).isoformat()}
            await db.users.update_one({"id": user["id"]}, {"$set": upd})
            if fails >= PIN_MAX_FAILS:
                raise HTTPException(status_code=429, detail=f"Demasiados intentos. Intenta de nuevo en {PIN_LOCK_MINUTES} minutos")
        # Mismo mensaje si el ID no existe o el PIN no coincide
        raise HTTPException(status_code=401, detail="ID de entrada o PIN incorrecto")
    await db.users.update_one({"id": user["id"]}, {"$set": {"pin_fails": 0, "pin_locked_until": None,
                                                           "last_pin_login_at": now.isoformat()}})
    # Entró con su PIN: la sesión ya está confirmada (si su PIN es de 4 dígitos, la app le pide crear el de 5)
    token = create_token(user["id"], user["email"], user["role"], pin_ok=True)
    return TokenResponse(
        access_token=token,
        user=UserResponse(
            id=user["id"], email=user["email"], name=user["name"], role=UserRole(user["role"]),
            phone=user.get("phone"), tecnico_roles=user.get("tecnico_roles") or [], has_pin=True,
            created_at=user["created_at"], pin_setup_required=_pin_setup_required(user),
        ),
    )


@api_router.put("/users/{user_id}/pin")
async def set_user_pin(user_id: str, data: PinUpdate, current_user: dict = Depends(require_roles([UserRole.ADMIN], strict=True))):
    """Asigna o cambia el ID de entrada y el PIN de un técnico (o quita el acceso con PIN)."""
    user = await db.users.find_one({"id": user_id}, {"_id": 0, "role": 1, "name": 1, "entry_id": 1})
    if not user:
        raise HTTPException(status_code=404, detail="Usuario no encontrado")
    if user["role"] != UserRole.TECNICO.value:
        raise HTTPException(status_code=400, detail="El ID de entrada y el PIN son solo para técnicos")
    if not data.pin and not data.entry_id:
        await db.users.update_one({"id": user_id}, {"$unset": {"pin_hash": "", "entry_id": ""}})
        return {"message": f"{user['name']} ya no ingresa con PIN", "has_pin": False, "entry_id": None}
    entry_id = await _free_entry_id(data.entry_id or user.get("entry_id"), user_id)
    upd: Dict[str, Any] = {"entry_id": entry_id, "pin_fails": 0, "pin_locked_until": None}
    if data.pin:
        upd["pin_hash"] = hash_password(_valid_pin(data.pin))
    else:
        existing = await db.users.find_one({"id": user_id, "pin_hash": {"$exists": True, "$ne": None}}, {"_id": 1})
        if not existing:
            raise HTTPException(status_code=400, detail="Escribe el PIN de 5 dígitos")
    await db.users.update_one({"id": user_id}, {"$set": upd})
    return {"message": f"Acceso de {user['name']} actualizado", "has_pin": True, "entry_id": entry_id}


class BulkTechnician(BaseModel):
    name: str
    entry_id: str
    pin: str
    phone: Optional[str] = None  # celular para enviarle el acceso por SMS


class BulkTechnicians(BaseModel):
    technicians: List[BulkTechnician]


@api_router.post("/users/technicians/bulk")
async def bulk_technicians(data: BulkTechnicians, current_user: dict = Depends(require_roles([UserRole.ADMIN], strict=True))):
    """Crea varios técnicos con ID de entrada y PIN en un paso. Si ya existe un técnico con ese nombre,
    solo se le asignan el ID y el PIN. Los correos y contraseñas internas se generan solos."""
    import secrets as _secrets
    items = data.technicians or []
    if not 1 <= len(items) <= 20:
        raise HTTPException(status_code=400, detail="Envía entre 1 y 20 técnicos")
    names = [(t.name or "").strip() for t in items]
    if any(not n for n in names):
        raise HTTPException(status_code=400, detail="Todos los técnicos necesitan nombre")
    if len({n.lower() for n in names}) != len(names):
        raise HTTPException(status_code=400, detail="Hay nombres repetidos en la lista")
    ids = [(t.entry_id or "").strip() for t in items]
    if len(set(ids)) != len(ids):
        raise HTTPException(status_code=400, detail="Hay ID de entrada repetidos en la lista")
    plan = []
    for t, name, eid in zip(items, names, ids):
        _valid_pin(t.pin)
        existing = await db.users.find_one({"name": {"$regex": f"^{re.escape(name)}$", "$options": "i"},
                                            "role": UserRole.TECNICO.value}, {"_id": 0, "id": 1})
        await _free_entry_id(eid, existing["id"] if existing else None)  # valida formato y que no lo use otro
        phone = (t.phone or "").strip() or None
        if phone and not sms.normalize_phone(phone):
            raise HTTPException(status_code=400, detail=f"{name}: el celular no es válido (10 dígitos, ej. 3001234567)")
        plan.append((name, eid, t.pin.strip(), existing, phone))
    now = datetime.now(timezone.utc).isoformat()
    results = []
    for name, eid, pin, existing, phone in plan:
        if existing:
            await db.users.update_one({"id": existing["id"]}, {"$set": {
                "entry_id": eid, "pin_hash": hash_password(pin), "pin_fails": 0, "pin_locked_until": None,
                **({"phone": phone} if phone else {})}})
            ph = phone or (await db.users.find_one({"id": existing["id"]}, {"_id": 0, "phone": 1}) or {}).get("phone")
            results.append({"id": existing["id"], "name": name, "entry_id": eid, "phone": ph, "action": "actualizado"})
            continue
        slug = re.sub(r"[^a-z0-9]+", ".", name.lower()).strip(".") or "tecnico"
        email = f"{slug}@tecnicos.polarizadosya.com"
        n = 1
        while await db.users.find_one({"email": email}, {"_id": 1}):
            n += 1
            email = f"{slug}{n}@tecnicos.polarizadosya.com"
        new_id = str(uuid.uuid4())
        await db.users.insert_one({
            "id": new_id, "email": email, "password": hash_password(_secrets.token_urlsafe(24)),
            "name": name, "role": UserRole.TECNICO.value, "phone": phone, "created_at": now,
            "entry_id": eid, "pin_hash": hash_password(pin), "created_by": current_user["id"],
        })
        results.append({"id": new_id, "name": name, "entry_id": eid, "phone": phone, "action": "creado"})
    return {"message": f"{sum(r['action'] == 'creado' for r in results)} técnicos creados, "
                       f"{sum(r['action'] == 'actualizado' for r in results)} actualizados", "results": results}


# ==================== ACCESOS POR SMS ====================
SMS_MAX_PER_USER_HOUR = 5


class AccessSms(BaseModel):
    pin: Optional[str] = None       # técnicos con ID de entrada: el PIN que se le acaba de poner
    password: Optional[str] = None  # demás usuarios: la contraseña que se le acaba de poner
    phone: Optional[str] = None     # celular si el usuario aún no tiene (se guarda)
    app_url: Optional[str] = None   # dirección de la app que se pone en el mensaje


@api_router.get("/sms/status")
async def sms_status(current_user: dict = Depends(require_roles([UserRole.ADMIN]))):
    return {"configured": sms.configured(), "simulated": sms.dry_run(), "provider": sms.provider()}


@api_router.post("/users/{user_id}/send-access-sms")
async def send_access_sms(user_id: str, data: AccessSms, request: Request,
                          current_user: dict = Depends(require_roles([UserRole.ADMIN], strict=True))):
    """Envía por SMS al celular del usuario sus datos de acceso. El PIN o la contraseña solo se envían
    si coinciden con los guardados, para no mandar datos equivocados."""
    if not sms.configured():
        raise HTTPException(status_code=400, detail="El envío de SMS no está configurado: faltan las claves de LabsMobile en Railway")
    user = await db.users.find_one({"id": user_id}, {"_id": 0})
    if not user:
        raise HTTPException(status_code=404, detail="Usuario no encontrado")
    phone_raw = (data.phone or "").strip() or user.get("phone")
    to = sms.normalize_phone(phone_raw)
    if not to:
        raise HTTPException(status_code=400, detail=f"{user['name']} no tiene un celular válido (10 dígitos, ej. 3001234567)")
    since = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
    if await db.sms_log.count_documents({"user_id": user_id, "ok": True, "at": {"$gte": since}}) >= SMS_MAX_PER_USER_HOUR:
        raise HTTPException(status_code=429, detail=f"Ya se enviaron {SMS_MAX_PER_USER_HOUR} SMS a {user['name']} en la última hora")

    origin = (data.app_url or request.headers.get("origin") or os.environ.get("FRONTEND_URL") or "").rstrip("/")
    if not re.fullmatch(r"https?://[\w.\-:]+", origin):
        origin = os.environ.get("FRONTEND_URL", "").rstrip("/")
    host = re.sub(r"^https?://", "", origin)
    sms_name = sms.plain_text(user["name"]).split(" ")[0][:20] or "Hola"
    if user.get("role") == UserRole.TECNICO.value and user.get("entry_id") and user.get("pin_hash"):
        pin = (data.pin or "").strip()
        if not re.fullmatch(r"\d{4,5}", pin) or not verify_password(pin, user["pin_hash"]):
            raise HTTPException(status_code=400, detail="El PIN no coincide con el del técnico; vuelve a ponérselo")
        # Corto, sin tildes y SIN enlace ni dominio: los operadores en Colombia filtran los SMS internacionales
        # que traen un enlace o un dominio (Twilio error 30007, probado con polarizados.space)
        body = f"PolarizadosYA! {sms_name}, entra a la app PolarizadosYA en Ingreso de tecnicos. ID {user['entry_id']} PIN {pin}"
    else:
        pwd = data.password or ""
        if not pwd or not user.get("password") or not verify_password(pwd, user["password"]):
            raise HTTPException(status_code=400, detail="La contraseña no coincide con la del usuario")
        body = f"PolarizadosYA! {sms_name}, entra a la app PolarizadosYA. Usuario {user['email']} Clave {pwd}"

    result = await sms.send_sms(to, body)
    now = datetime.now(timezone.utc).isoformat()
    await db.sms_log.insert_one({"id": str(uuid.uuid4()), "user_id": user_id, "to": sms.mask_phone(to), "kind": "acceso",
                                 "ok": result["ok"], "provider_id": result.get("id"), "error": result.get("error"),
                                 "sent_by": current_user["id"], "at": now})
    if not result["ok"]:
        raise HTTPException(status_code=502, detail=f"No se pudo enviar el SMS: {result.get('error')}")
    if data.phone and data.phone.strip() != (user.get("phone") or ""):
        await db.users.update_one({"id": user_id}, {"$set": {"phone": data.phone.strip()}})
    return {"message": f"SMS enviado a {user['name']} ({sms.mask_phone(to)})", "simulated": sms.dry_run()}


def _clean_username(raw: Optional[str]) -> Optional[str]:
    """Nombre de usuario en minúsculas, sin tildes ni espacios: "Angélica S" → "angelicas". 3 a 30 letras, números, punto o guion."""
    if not raw or not str(raw).strip():
        return None
    import unicodedata
    u = unicodedata.normalize("NFKD", str(raw).strip().lower())
    u = "".join(ch for ch in u if not unicodedata.combining(ch)).replace(" ", "")
    if not re.fullmatch(r"[a-z0-9._-]{3,30}", u):
        raise HTTPException(status_code=400, detail="El usuario debe tener de 3 a 30 letras o números (sin espacios)")
    return u


async def _login_taken(value: str, exclude_id: Optional[str] = None) -> bool:
    """Un correo o nombre de usuario ya lo usa otra cuenta para entrar."""
    q: Dict[str, Any] = {"$or": [{"email": value}, {"username": value}]}
    if exclude_id:
        q["id"] = {"$ne": exclude_id}
    return bool(await db.users.find_one(q, {"_id": 1}))


@api_router.post("/auth/register", response_model=TokenResponse)
async def register(user_data: UserCreate, current_user: dict = Depends(require_roles([UserRole.ADMIN], strict=True))):
    username = _clean_username(user_data.username)
    email = str(user_data.email).strip().lower() if user_data.email else None
    if not email and not username:
        raise HTTPException(status_code=400, detail="Escribe el correo o el nombre de usuario")
    if email and await _login_taken(email):
        raise HTTPException(status_code=400, detail="El email ya está registrado")
    if username and await _login_taken(username):
        raise HTTPException(status_code=400, detail=f"El usuario {username} ya existe")
    if len(user_data.password or "") < 6:
        raise HTTPException(status_code=400, detail="La contraseña debe tener al menos 6 caracteres")
    
    user_id = str(uuid.uuid4())
    user_doc = {
        "id": user_id,
        "email": email or username,  # sin correo, el usuario sirve también como identificador
        "username": username,
        "password": hash_password(user_data.password),
        "name": user_data.name,
        "role": user_data.role.value,
        "phone": user_data.phone,
        "created_at": datetime.now(timezone.utc).isoformat()
    }
    if user_data.pin or user_data.entry_id:
        if user_data.role != UserRole.TECNICO:
            raise HTTPException(status_code=400, detail="El ID de entrada y el PIN son solo para técnicos")
        if not (user_data.pin and user_data.entry_id):
            raise HTTPException(status_code=400, detail="El técnico necesita ID de entrada y PIN")
        user_doc["pin_hash"] = hash_password(_valid_pin(user_data.pin))
        user_doc["entry_id"] = await _free_entry_id(user_data.entry_id)
    await db.users.insert_one(user_doc)
    
    token = create_token(user_id, user_doc["email"], user_data.role.value)
    return TokenResponse(
        access_token=token,
        user=UserResponse(
            id=user_id, email=user_doc["email"], username=username, name=user_data.name,
            role=user_data.role, phone=user_data.phone, has_pin=bool(user_doc.get("pin_hash")),
            entry_id=user_doc.get("entry_id"),
            created_at=user_doc["created_at"]
        )
    )

@api_router.post("/auth/login", response_model=TokenResponse)
async def login(credentials: UserLogin):
    raw = str(credentials.email or "").strip()
    low = raw.lower()
    user = await db.users.find_one({"email": raw}, {"_id": 0}) \
        or await db.users.find_one({"$or": [{"email": low}, {"username": low}]}, {"_id": 0})
    if not user or not verify_password(credentials.password, user["password"]):
        raise HTTPException(status_code=401, detail="Credenciales inválidas")
    
    # Con contraseña la sesión empieza bloqueada: después pide el PIN personal (o crearlo, si no tiene el de 5 dígitos)
    token = create_token(user["id"], user["email"], user["role"], pin_ok=False)
    return TokenResponse(
        access_token=token,
        user=UserResponse(
            id=user["id"], email=user["email"], name=user["name"],
            role=UserRole(user["role"]), phone=user.get("phone"), created_at=user["created_at"],
            must_change_password=bool(user.get("must_change_password")), username=user.get("username"),
            has_pin=bool(user.get("pin_hash")), pin_required=True, pin_setup_required=_pin_setup_required(user),
        )
    )

def _me_response(u: dict, pin_ok: bool) -> UserResponse:
    setup = _pin_setup_required(u)
    return UserResponse(
        id=u["id"], email=u["email"], name=u["name"],
        role=UserRole(u["role"]), phone=u.get("phone"), created_at=u["created_at"],
        tecnico_roles=u.get("tecnico_roles") or [], has_pin=bool(u.get("pin_hash")) and not setup,
        must_change_password=bool(u.get("must_change_password")), username=u.get("username"),
        pin_required=not pin_ok, pin_setup_required=setup,
    )


@api_router.get("/auth/me", response_model=UserResponse)
async def get_me(current_user: dict = Depends(get_session_user)):
    return _me_response(current_user, current_user["_pin_ok"])


class SessionPin(BaseModel):
    pin: str


@api_router.post("/auth/session-pin", response_model=TokenResponse)
async def confirm_session_pin(data: SessionPin, current_user: dict = Depends(get_session_user)):
    """Confirma el PIN personal después de entrar con la contraseña: devuelve la sesión ya desbloqueada."""
    user = await _check_own_pin(current_user["id"], data.pin, "entrar")
    await db.users.update_one({"id": user["id"]}, {"$set": {"last_pin_login_at": datetime.now(timezone.utc).isoformat()}})
    return TokenResponse(access_token=create_token(user["id"], user["email"], user["role"], pin_ok=True),
                         user=_me_response(user, True))


class OwnPasswordChange(BaseModel):
    current_password: str
    new_password: str


@api_router.put("/auth/me/password")
async def change_own_password(data: OwnPasswordChange, current_user: dict = Depends(get_session_user)):
    """El usuario cambia su contraseña (obligatorio la primera vez si la cuenta se creó con una temporal)."""
    user = await db.users.find_one({"id": current_user["id"]}, {"_id": 0, "password": 1})
    if not user or not verify_password(data.current_password or "", user["password"]):
        raise HTTPException(status_code=400, detail="La contraseña actual no es correcta")
    new = data.new_password or ""
    if len(new) < 8:
        raise HTTPException(status_code=400, detail="La contraseña nueva debe tener al menos 8 caracteres")
    if new == data.current_password:
        raise HTTPException(status_code=400, detail="La contraseña nueva debe ser diferente a la temporal")
    await db.users.update_one({"id": current_user["id"]}, {"$set": {
        "password": hash_password(new), "must_change_password": False,
        "password_changed_at": datetime.now(timezone.utc).isoformat()}})
    return {"message": "Contraseña actualizada"}


class OwnPinChange(BaseModel):
    current_pin: Optional[str] = None
    new_pin: str
    password: Optional[str] = None   # para crear el primer PIN (coordinador / asesor)


@api_router.put("/auth/me/pin")
async def change_own_pin(data: OwnPinChange, current_user: dict = Depends(get_session_user)):
    """Crear el PIN personal de 5 dígitos (si no tiene, o tiene uno de 4) o cambiarlo (pide el actual).
    Al crearlo, la sesión queda desbloqueada. 5 fallos bloquean el cambio (y el ingreso) 5 minutos."""
    user = await db.users.find_one({"id": current_user["id"]}, {"_id": 0})
    if user and _pin_setup_required(user):
        # Recién entró con su contraseña o con su PIN anterior: crea el PIN de 5 dígitos
        new_pin = _valid_pin(data.new_pin)
        await db.users.update_one({"id": user["id"]}, {"$set": {
            "pin_hash": hash_password(new_pin), "pin_len": PIN_LENGTH, "pin_fails": 0, "pin_locked_until": None,
            "pin_changed_at": datetime.now(timezone.utc).isoformat()}})
        user = await db.users.find_one({"id": user["id"]}, {"_id": 0})
        return {"message": "PIN creado. Úsalo al entrar y para aprobar dentro de la app", "has_pin": True,
                "access_token": create_token(user["id"], user["email"], user["role"], pin_ok=True),
                "user": _me_response(user, True).model_dump()}
    if not current_user.get("_pin_ok"):
        raise HTTPException(status_code=403, detail=SESSION_PIN_REQUIRED)
    if not user or not user.get("pin_hash"):
        raise HTTPException(status_code=400, detail="Tu usuario no ingresa con PIN")
    now = datetime.now(timezone.utc)
    if user.get("pin_locked_until") and datetime.fromisoformat(user["pin_locked_until"]) > now:
        mins = max(1, int((datetime.fromisoformat(user["pin_locked_until"]) - now).total_seconds() // 60) + 1)
        raise HTTPException(status_code=429, detail=f"Demasiados intentos. Intenta de nuevo en {mins} minuto(s)")
    current = (data.current_pin or "").strip()
    if not re.fullmatch(r"\d{4,5}", current) or not verify_password(current, user["pin_hash"]):
        fails = int(user.get("pin_fails") or 0) + 1
        if fails >= PIN_MAX_FAILS:
            await db.users.update_one({"id": user["id"]}, {"$set": {
                "pin_fails": 0, "pin_locked_until": (now + timedelta(minutes=PIN_LOCK_MINUTES)).isoformat()}})
            raise HTTPException(status_code=429, detail=f"Demasiados intentos. Intenta de nuevo en {PIN_LOCK_MINUTES} minutos")
        await db.users.update_one({"id": user["id"]}, {"$set": {"pin_fails": fails}})
        raise HTTPException(status_code=400, detail="El PIN actual no es correcto")
    new_pin = _valid_pin(data.new_pin)
    if new_pin == current:
        raise HTTPException(status_code=400, detail="El PIN nuevo debe ser diferente al actual")
    await db.users.update_one({"id": user["id"]}, {"$set": {
        "pin_hash": hash_password(new_pin), "pin_len": PIN_LENGTH, "pin_fails": 0, "pin_locked_until": None,
        "pin_changed_at": now.isoformat()}})
    return {"message": "PIN actualizado. Úsalo la próxima vez que ingreses"}

# ==================== USERS ENDPOINTS ====================
# ==================== BORRAR USUARIOS CON PIN ====================
DELETE_USER_PIN_KEY = "delete_user_pin"
ACTIVE_ORDER_STATUSES = [OrderStatus.EN_REVISION.value, OrderStatus.EN_CORTE.value, OrderStatus.ASIGNADO.value,
                         OrderStatus.EN_PROCESO.value, OrderStatus.EN_CALIDAD.value]


class DeleteUserRequest(BaseModel):
    pin: str


class DeleteUserPinUpdate(BaseModel):
    pin: str


@api_router.get("/settings/delete-user-pin")
async def get_delete_user_pin_status(current_user: dict = Depends(require_roles([UserRole.ADMIN], strict=True))):
    """Si el PIN para borrar usuarios está configurado. El PIN no se muestra."""
    doc = await db.settings.find_one({"key": DELETE_USER_PIN_KEY}, {"_id": 0, "value_hash": 1, "updated_at": 1, "updated_by_name": 1})
    return {"configured": bool((doc or {}).get("value_hash")), "updated_at": (doc or {}).get("updated_at"),
            "updated_by_name": (doc or {}).get("updated_by_name")}


@api_router.put("/settings/delete-user-pin")
async def update_delete_user_pin(data: DeleteUserPinUpdate, current_user: dict = Depends(require_roles([UserRole.ADMIN], strict=True))):
    """Crea o cambia el PIN para borrar usuarios (4 a 10 dígitos). Se guarda cifrado."""
    pin = (data.pin or "").strip()
    if not pin.isdigit() or not 4 <= len(pin) <= 10:
        raise HTTPException(status_code=400, detail="El PIN debe ser numérico de 4 a 10 dígitos")
    await db.settings.update_one({"key": DELETE_USER_PIN_KEY}, {"$set": {
        "key": DELETE_USER_PIN_KEY, "value_hash": hash_password(pin), "fails": 0, "locked_until": None,
        "updated_at": datetime.now(timezone.utc).isoformat(), "updated_by": current_user["id"],
        "updated_by_name": current_user.get("name")}}, upsert=True)
    return {"message": "PIN para borrar usuarios actualizado", "configured": True}


async def _verify_delete_user_pin(pin: str):
    """Valida el PIN de borrado con bloqueo de 5 minutos tras 5 intentos fallidos."""
    doc = await db.settings.find_one({"key": DELETE_USER_PIN_KEY}, {"_id": 0})
    if not (doc or {}).get("value_hash"):
        raise HTTPException(status_code=400, detail="Falta crear el PIN para borrar usuarios en Configuración")
    now = datetime.now(timezone.utc)
    if doc.get("locked_until") and datetime.fromisoformat(doc["locked_until"]) > now:
        raise HTTPException(status_code=429, detail="PIN bloqueado por intentos fallidos: espera unos minutos")
    if not pin or not verify_password(str(pin).strip(), doc["value_hash"]):
        fails = int(doc.get("fails") or 0) + 1
        upd = {"fails": fails}
        if fails >= 5:
            upd = {"fails": 0, "locked_until": (now + timedelta(minutes=5)).isoformat()}
        await db.settings.update_one({"key": DELETE_USER_PIN_KEY}, {"$set": upd})
        raise HTTPException(status_code=400, detail="PIN incorrecto")
    if doc.get("fails"):
        await db.settings.update_one({"key": DELETE_USER_PIN_KEY}, {"$set": {"fails": 0, "locked_until": None}})


@api_router.post("/users/{user_id}/delete")
async def delete_user(user_id: str, data: DeleteUserRequest, current_user: dict = Depends(require_roles([UserRole.ADMIN], strict=True))):
    """Borra un usuario con el PIN de borrado. Las órdenes conservan su nombre; queda copia en deleted_users.
    No deja borrarse a sí mismo, al último administrador ni a un técnico con servicios activos (sin contar pruebas)."""
    user = await db.users.find_one({"id": user_id}, {"_id": 0})
    if not user:
        raise HTTPException(status_code=404, detail="Usuario no encontrado")
    if user_id == current_user["id"]:
        raise HTTPException(status_code=400, detail="No puedes borrar tu propio usuario")
    if user.get("role") == UserRole.ADMIN.value and await db.users.count_documents({"role": UserRole.ADMIN.value}) <= 1:
        raise HTTPException(status_code=400, detail="No se puede borrar el único administrador")
    if user.get("role") == UserRole.TECNICO.value:
        active = await db.orders.count_documents({
            "status": {"$in": ACTIVE_ORDER_STATUSES}, "is_test": {"$ne": True},
            "$or": [{"assigned_technicians.id": user_id}, {"assigned_technician_id": user_id}, {"assigned_technician_2_id": user_id}]})
        if active:
            raise HTTPException(status_code=400, detail=f"{user['name']} tiene {active} servicio(s) activo(s): reasígnalos antes de borrarlo")
    await _verify_delete_user_pin(data.pin)
    now = datetime.now(timezone.utc).isoformat()
    snapshot = {k: v for k, v in user.items() if k not in ("password", "pin_hash")}
    await db.deleted_users.insert_one({**snapshot, "deleted_at": now, "deleted_by": current_user["id"],
                                       "deleted_by_name": current_user.get("name")})
    await db.users.delete_one({"id": user_id})
    await db.alerts.delete_many({"recipient_id": user_id, "read": False})
    logging.getLogger(__name__).info(f"[usuarios] {current_user.get('name')} borró a {user['name']} ({user.get('role')})")
    return {"message": f"Usuario {user['name']} borrado"}


@api_router.get("/users", response_model=List[UserResponse])
async def get_users(role: Optional[str] = None, current_user: dict = Depends(get_current_user)):
    query = {}
    if role:
        query["role"] = role
    users = await db.users.find(query, {"_id": 0, "password": 0}).to_list(1000)
    return [UserResponse(
        id=u["id"], email=u["email"], name=u["name"],
        role=UserRole(u["role"]), phone=u.get("phone"),
        sede_id=u.get("sede_id"), sede_nombre=u.get("sede_nombre"),
        tecnico_roles=u.get("tecnico_roles") or [],
        has_pin=bool(u.get("pin_hash")),
        entry_id=u.get("entry_id") if current_user["role"] == UserRole.ADMIN.value else None,
        username=u.get("username"),
        created_at=u["created_at"]
    ) for u in users]

@api_router.get("/users/technicians", response_model=List[UserResponse])
async def get_technicians(current_user: dict = Depends(get_current_user)):
    users = await db.users.find({"role": "tecnico"}, {"_id": 0, "password": 0}).to_list(1000)
    return [UserResponse(
        id=u["id"], email=u["email"], name=u["name"],
        role=UserRole(u["role"]), phone=u.get("phone"),
        sede_id=u.get("sede_id"), sede_nombre=u.get("sede_nombre"),
        tecnico_roles=u.get("tecnico_roles") or [],
        has_pin=bool(u.get("pin_hash")),
        entry_id=u.get("entry_id") if current_user["role"] == UserRole.ADMIN.value else None,
        username=u.get("username"),
        created_at=u["created_at"]
    ) for u in users]


# ==================== SEDES (Sucursales) ====================
class Sede(BaseModel):
    nombre: str
    direccion: Optional[str] = None
    telefono: Optional[str] = None

@api_router.get("/sedes")
async def list_sedes(current_user: dict = Depends(get_current_user)):
    items = await db.sedes.find({}, {"_id": 0}).sort("nombre", 1).to_list(500)
    return items

@api_router.post("/sedes")
async def create_sede(data: Sede, current_user: dict = Depends(require_roles([UserRole.ADMIN]))):
    if not data.nombre.strip():
        raise HTTPException(status_code=400, detail="El nombre es requerido")
    doc = {
        "id": str(uuid.uuid4()),
        "nombre": data.nombre.strip(),
        "direccion": data.direccion,
        "telefono": data.telefono,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    await db.sedes.insert_one(doc)
    doc.pop("_id", None)
    return doc

@api_router.put("/sedes/{sede_id}")
async def update_sede(sede_id: str, data: Sede, current_user: dict = Depends(require_roles([UserRole.ADMIN]))):
    update = {"nombre": data.nombre.strip(), "direccion": data.direccion, "telefono": data.telefono}
    res = await db.sedes.update_one({"id": sede_id}, {"$set": update})
    if res.matched_count == 0:
        raise HTTPException(status_code=404, detail="Sede no encontrada")
    return {"message": "Sede actualizada"}

@api_router.delete("/sedes/{sede_id}")
async def delete_sede(sede_id: str, current_user: dict = Depends(require_roles([UserRole.ADMIN]))):
    res = await db.sedes.delete_one({"id": sede_id})
    if res.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Sede no encontrada")
    return {"message": "Sede eliminada"}


# ==================== CAR SERIES (Consejo de Corte) ====================
class CarSeries(BaseModel):
    brand: str
    model: str
    version: Optional[str] = None
    # {part_id: medida_cm}
    part_measurements: Dict[str, float] = {}
    notes: Optional[str] = None

@api_router.get("/car-series")
async def list_car_series(current_user: dict = Depends(get_current_user)):
    items = await db.car_series.find({}, {"_id": 0}).sort([("brand", 1), ("model", 1)]).to_list(1000)
    return items

@api_router.post("/car-series")
async def create_car_series(data: CarSeries, current_user: dict = Depends(require_roles([UserRole.ADMIN, UserRole.CORTE]))):
    if not data.brand.strip() or not data.model.strip():
        raise HTTPException(status_code=400, detail="Marca y modelo son requeridos")
    doc = {
        "id": str(uuid.uuid4()),
        "brand": data.brand.strip(),
        "model": data.model.strip(),
        "version": (data.version or "").strip() or None,
        "part_measurements": data.part_measurements or {},
        "notes": data.notes,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    await db.car_series.insert_one(doc)
    doc.pop("_id", None)
    return doc

@api_router.put("/car-series/{series_id}")
async def update_car_series(series_id: str, data: CarSeries, current_user: dict = Depends(require_roles([UserRole.ADMIN, UserRole.CORTE]))):
    update = {
        "brand": data.brand.strip(),
        "model": data.model.strip(),
        "version": (data.version or "").strip() or None,
        "part_measurements": data.part_measurements or {},
        "notes": data.notes,
    }
    res = await db.car_series.update_one({"id": series_id}, {"$set": update})
    if res.matched_count == 0:
        raise HTTPException(status_code=404, detail="Serie no encontrada")
    return {"message": "Serie actualizada"}

@api_router.delete("/car-series/{series_id}")
async def delete_car_series(series_id: str, current_user: dict = Depends(require_roles([UserRole.ADMIN, UserRole.CORTE]))):
    res = await db.car_series.delete_one({"id": series_id})
    if res.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Serie no encontrada")
    return {"message": "Serie eliminada"}

@api_router.get("/car-series/suggest")
async def suggest_car_series(brand: Optional[str] = None, model: Optional[str] = None, current_user: dict = Depends(get_current_user)):
    """Auto-sugerencia: devuelve series que coinciden con brand+model (case-insensitive, contains)."""
    query = {}
    if brand:
        query["brand"] = {"$regex": re.escape(brand.strip()), "$options": "i"}
    if model:
        query["model"] = {"$regex": re.escape(model.strip()), "$options": "i"}
    items = await db.car_series.find(query, {"_id": 0}).limit(20).to_list(20)
    return items


# ==================== SERVICE EXTRAS (Sunroof y otros) ====================
class ServiceExtra(BaseModel):
    nombre: str
    price: float
    trigger_part: Optional[str] = None  # id de VEHICLE_PARTS que activa el extra (ej. 'sunroof')
    active: bool = True

@api_router.get("/service-extras")
async def list_service_extras(current_user: dict = Depends(get_current_user)):
    items = await db.service_extras.find({}, {"_id": 0}).sort("nombre", 1).to_list(100)
    return items

@api_router.post("/service-extras")
async def create_service_extra(data: ServiceExtra, current_user: dict = Depends(require_roles([UserRole.ADMIN]))):
    if not data.nombre.strip():
        raise HTTPException(status_code=400, detail="Nombre requerido")
    doc = {
        "id": str(uuid.uuid4()),
        "nombre": data.nombre.strip(),
        "price": float(data.price),
        "trigger_part": data.trigger_part,
        "active": bool(data.active),
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    await db.service_extras.insert_one(doc)
    doc.pop("_id", None)
    return doc

@api_router.put("/service-extras/{extra_id}")
async def update_service_extra(extra_id: str, data: ServiceExtra, current_user: dict = Depends(require_roles([UserRole.ADMIN]))):
    update = {"nombre": data.nombre.strip(), "price": float(data.price), "trigger_part": data.trigger_part, "active": bool(data.active)}
    res = await db.service_extras.update_one({"id": extra_id}, {"$set": update})
    if res.matched_count == 0:
        raise HTTPException(status_code=404, detail="Extra no encontrado")
    return {"message": "Extra actualizado"}

@api_router.delete("/service-extras/{extra_id}")
async def delete_service_extra(extra_id: str, current_user: dict = Depends(require_roles([UserRole.ADMIN]))):
    res = await db.service_extras.delete_one({"id": extra_id})
    if res.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Extra no encontrado")
    return {"message": "Extra eliminado"}


# ==================== SERVICE ROUTES (Hoja de Ruta - reglas de asignación) ====================
# Cada regla define: qué combinación de servicios la dispara y cuántos técnicos por rol necesita.
class RouteSlotDef(BaseModel):
    role: str  # 'lavado' | 'ceramico' | 'polarizado' | 'ppf' | 'accesorios' | 'latoneria_pintura' | 'detailing' | otro custom
    count: int = 1
    label: Optional[str] = None  # etiqueta opcional para el slot

class ServiceRoute(BaseModel):
    nombre: str  # p.ej. "Ultrasecure + Polarizado"
    service_triggers: List[str] = []  # ids/nombres de servicios que deben estar todos presentes para activar
    slots: List[RouteSlotDef] = []
    active: bool = True

@api_router.get("/service-routes")
async def list_service_routes(current_user: dict = Depends(get_current_user)):
    items = await db.service_routes.find({}, {"_id": 0}).sort("nombre", 1).to_list(200)
    return items

@api_router.post("/service-routes")
async def create_service_route(data: ServiceRoute, current_user: dict = Depends(require_roles([UserRole.ADMIN]))):
    if not data.nombre.strip():
        raise HTTPException(status_code=400, detail="Nombre requerido")
    doc = {
        "id": str(uuid.uuid4()),
        "nombre": data.nombre.strip(),
        "service_triggers": [s.strip() for s in data.service_triggers if s.strip()],
        "slots": [s.model_dump() for s in data.slots],
        "active": bool(data.active),
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    await db.service_routes.insert_one(doc)
    doc.pop("_id", None)
    return doc

@api_router.put("/service-routes/{route_id}")
async def update_service_route(route_id: str, data: ServiceRoute, current_user: dict = Depends(require_roles([UserRole.ADMIN]))):
    update = {
        "nombre": data.nombre.strip(),
        "service_triggers": [s.strip() for s in data.service_triggers if s.strip()],
        "slots": [s.model_dump() for s in data.slots],
        "active": bool(data.active),
    }
    res = await db.service_routes.update_one({"id": route_id}, {"$set": update})
    if res.matched_count == 0:
        raise HTTPException(status_code=404, detail="Regla no encontrada")
    return {"message": "Regla actualizada"}

@api_router.delete("/service-routes/{route_id}")
async def delete_service_route(route_id: str, current_user: dict = Depends(require_roles([UserRole.ADMIN]))):
    res = await db.service_routes.delete_one({"id": route_id})
    if res.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Regla no encontrada")
    return {"message": "Regla eliminada"}


# ==================== ORDER ROUTE (Hoja de Ruta por Orden) ====================
def _order_service_names(order: dict) -> List[str]:
    """Colecta ids/nombres de servicios de la orden en lowercase para matching."""
    names = []
    for s in (order.get("services") or []):
        for key in ("service", "serviceId", "name", "category", "description"):
            v = s.get(key)
            if v:
                names.append(str(v).lower())
    return names

def _match_service_route(order: dict, routes: List[dict]) -> Optional[dict]:
    """Escoge la primera regla activa cuyos triggers estén TODOS presentes en los servicios de la orden.
    Prefiere reglas con más triggers (más específicas)."""
    order_names = " ".join(_order_service_names(order))
    matches = []
    for r in routes:
        if not r.get("active", True):
            continue
        trigs = [t.lower() for t in (r.get("service_triggers") or []) if t]
        if not trigs:
            continue
        if all(t in order_names for t in trigs):
            matches.append(r)
    matches.sort(key=lambda r: len(r.get("service_triggers") or []), reverse=True)
    return matches[0] if matches else None

IVA_RATE = 0.19


def _round_peso(value: float) -> int:
    """Redondeo al peso (mitad hacia arriba), como en la liquidación de retenciones."""
    return int(float(value) + 0.5)


def _retention_base(order: dict) -> Dict[str, float]:
    """Las retenciones se liquidan sobre la base gravable (valor antes de IVA), no sobre el total."""
    total = float(order.get("final_value") or order.get("negotiated_value") or 0)
    if order.get("requires_invoice"):
        # tax_base: base gravable guardada en el check-in (ya con el descuento); órdenes anteriores: total / 1,19
        base = order.get("tax_base")
        base = _round_peso(total / (1 + IVA_RATE)) if base is None else base
    else:
        base = total
    return {"base": base, "iva": round(total - base, 2), "total": total}


def _order_retention(order: dict) -> float:
    """Valor retenido por el cliente (Reteica + Retefuente): se descuenta de lo que debe pagar."""
    snap = order.get("retention_snapshot") or {}
    return float(snap.get("total_retention") or 0) if order.get("retention_applied") else 0.0


def _payment_status(order: dict) -> str:
    """Devuelve 'paid' | 'partial' | 'pending' desde datos de facturación."""
    total = float(order.get("final_value") or order.get("negotiated_value") or 0) - _order_retention(order)
    paid = float(order.get("amount_paid") or 0)
    if total <= 0:
        return "pending"
    if paid >= total - 0.01:
        return "paid"
    if paid > 0:
        return "partial"
    return "pending"

@api_router.post("/orders/{order_id}/route/init")
async def init_order_route(order_id: str, current_user: dict = Depends(require_roles([UserRole.ADMIN, UserRole.COORDINADOR]))):
    """Genera los slots de la hoja de ruta según la regla que empate con los servicios de la orden."""
    order = await db.orders.find_one({"id": order_id}, {"_id": 0})
    if not order:
        raise HTTPException(status_code=404, detail="Orden no encontrada")
    routes = await db.service_routes.find({}, {"_id": 0}).to_list(200)
    matched = _match_service_route(order, routes)
    slots = []
    if matched:
        idx = 0
        for slot_def in matched.get("slots") or []:
            for _ in range(int(slot_def.get("count") or 1)):
                idx += 1
                slots.append({
                    "id": str(uuid.uuid4()),
                    "index": idx,
                    "role": slot_def["role"],
                    "label": slot_def.get("label") or slot_def["role"].replace("_", " ").title(),
                    "technician_id": None,
                    "technician_name": None,
                    "agencia_nombre": None,
                    "status": "pendiente",  # pendiente | en_proceso | completado
                    "started_at": None,
                    "completed_at": None,
                })
    await db.orders.update_one(
        {"id": order_id},
        {"$set": {
            "route_slots": slots,
            "route_rule_id": matched["id"] if matched else None,
            "route_rule_name": matched["nombre"] if matched else None,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }}
    )
    return {"matched_rule": matched["nombre"] if matched else None, "slots": slots}


class AssignRouteSlot(BaseModel):
    technician_id: Optional[str] = None
    technician_name: Optional[str] = None  # override manual
    agencia_nombre: Optional[str] = None  # para latonería_pintura (tercero)

@api_router.post("/orders/{order_id}/route/slots/{slot_id}/assign")
async def assign_route_slot(order_id: str, slot_id: str, data: AssignRouteSlot, current_user: dict = Depends(require_roles([UserRole.ADMIN, UserRole.COORDINADOR]))):
    order = await db.orders.find_one({"id": order_id}, {"_id": 0})
    if not order:
        raise HTTPException(status_code=404, detail="Orden no encontrada")
    slots = order.get("route_slots") or []
    idx = next((i for i, s in enumerate(slots) if s["id"] == slot_id), None)
    if idx is None:
        raise HTTPException(status_code=404, detail="Slot no encontrado")
    tech_name = data.technician_name
    if data.technician_id:
        tech = await db.users.find_one({"id": data.technician_id}, {"_id": 0})
        if not tech:
            raise HTTPException(status_code=404, detail="Técnico no encontrado")
        tech_name = tech.get("name")
        # Validación soft: warning si no tiene el rol requerido (permitir de todos modos)
    slots[idx]["technician_id"] = data.technician_id
    slots[idx]["technician_name"] = tech_name
    slots[idx]["agencia_nombre"] = data.agencia_nombre
    await db.orders.update_one({"id": order_id}, {"$set": {"route_slots": slots, "updated_at": datetime.now(timezone.utc).isoformat()}})
    return {"message": "Slot asignado", "slot": slots[idx]}


class StartRouteSlot(BaseModel):
    service_time_minutes: Optional[int] = None


class CompleteRouteSlot(BaseModel):
    notes: Optional[str] = None
    completion_photos: Optional[List[str]] = None  # base64 data URLs, mín. 5 y máx. 10


@api_router.post("/orders/{order_id}/route/slots/{slot_id}/start")
async def start_route_slot(order_id: str, slot_id: str, data: Optional[StartRouteSlot] = None, current_user: dict = Depends(get_current_user)):
    order = await db.orders.find_one({"id": order_id}, {"_id": 0})
    if not order:
        raise HTTPException(status_code=404, detail="Orden no encontrada")
    slots = order.get("route_slots") or []
    idx = next((i for i, s in enumerate(slots) if s["id"] == slot_id), None)
    if idx is None:
        raise HTTPException(status_code=404, detail="Slot no encontrado")
    slots[idx]["status"] = "en_proceso"
    slots[idx]["started_at"] = datetime.now(timezone.utc).isoformat()
    # Persistir tiempo estimado si viene o usar el de la orden
    stm = None
    if data and data.service_time_minutes:
        stm = int(data.service_time_minutes)
    elif order.get("service_time_minutes"):
        stm = int(order["service_time_minutes"])
    if stm:
        slots[idx]["service_time_minutes"] = stm
    await db.orders.update_one({"id": order_id}, {"$set": {"route_slots": slots}})
    return {"message": "Slot iniciado", "slot": slots[idx]}


@api_router.post("/orders/{order_id}/route/slots/{slot_id}/complete")
async def complete_route_slot(order_id: str, slot_id: str, data: Optional[CompleteRouteSlot] = None, current_user: dict = Depends(get_current_user)):
    order = await db.orders.find_one({"id": order_id}, {"_id": 0})
    if not order:
        raise HTTPException(status_code=404, detail="Orden no encontrada")
    slots = order.get("route_slots") or []
    idx = next((i for i, s in enumerate(slots) if s["id"] == slot_id), None)
    if idx is None:
        raise HTTPException(status_code=404, detail="Slot no encontrado")
    if len([p for p in ((data.completion_photos if data else None) or []) if p]) < MIN_COMPLETION_PHOTOS:
        raise HTTPException(status_code=400, detail=f"Adjunta mínimo {MIN_COMPLETION_PHOTOS} fotos del servicio terminado")
    slots[idx]["status"] = "completado"
    slots[idx]["completed_at"] = datetime.now(timezone.utc).isoformat()
    if data:
        if data.notes:
            slots[idx]["notes"] = data.notes
        if data.completion_photos:
            slots[idx]["completion_photos"] = data.completion_photos[:10]
    update_fields = {"route_slots": slots, "updated_at": datetime.now(timezone.utc).isoformat()}
    # Si todos completados, avanzar a "servicio_completado" (listo para Facturación)
    all_done = all(s["status"] == "completado" for s in slots) and bool(slots)
    if all_done:
        now = datetime.now(timezone.utc).isoformat()
        if order.get("is_postventa"):
            update_fields["status"] = OrderStatus.SERVICIO_COMPLETADO.value
        else:
            update_fields.update(_quality_entry_fields(now))
        update_fields["service_completed_at"] = now
    await db.orders.update_one({"id": order_id}, {"$set": update_fields})
    if all_done and not order.get("is_postventa"):
        await _notify_quality(order)
    return {"message": "Slot completado", "all_done": all_done}


class UserRoleUpdate(BaseModel):
    role: UserRole


@api_router.put("/users/{user_id}/role")
async def update_user_role(user_id: str, data: UserRoleUpdate, current_user: dict = Depends(require_roles([UserRole.ADMIN], strict=True))):
    if user_id == current_user["id"]:
        raise HTTPException(status_code=400, detail="No puedes cambiar tu propio rol")
    res = await db.users.update_one({"id": user_id}, {"$set": {"role": data.role.value}})
    if res.matched_count == 0:
        raise HTTPException(status_code=404, detail="Usuario no encontrado")
    return {"message": "Rol actualizado", "role": data.role.value}


@api_router.post("/users/{user_id}/reset-pin")
async def reset_user_pin(user_id: str, current_user: dict = Depends(require_roles([UserRole.ADMIN], strict=True))):
    """El administrador borra el PIN de un usuario que lo olvidó: al entrar de nuevo, la app le pide crear uno."""
    user = await db.users.find_one({"id": user_id}, {"_id": 0, "id": 1, "name": 1, "role": 1})
    if not user:
        raise HTTPException(status_code=404, detail="Usuario no encontrado")
    if user["role"] == UserRole.TECNICO.value:
        raise HTTPException(status_code=400, detail="A los técnicos asígnales un PIN nuevo con su ID de entrada")
    await db.users.update_one({"id": user_id}, {"$unset": {"pin_hash": "", "pin_len": ""},
                                                "$set": {"pin_fails": 0, "pin_locked_until": None}})
    return {"message": f"PIN de {user['name']} borrado: al entrar creará uno nuevo"}


class UserProfileUpdate(BaseModel):
    name: str
    username: Optional[str] = None  # vacío = sin nombre de usuario


@api_router.put("/users/{user_id}/profile")
async def update_user_profile(user_id: str, data: UserProfileUpdate, current_user: dict = Depends(require_roles([UserRole.ADMIN], strict=True))):
    """El administrador corrige el nombre y el nombre de usuario de una cuenta."""
    user = await db.users.find_one({"id": user_id}, {"_id": 0, "id": 1, "email": 1, "username": 1})
    if not user:
        raise HTTPException(status_code=404, detail="Usuario no encontrado")
    name = " ".join((data.name or "").split())
    if len(name) < 3:
        raise HTTPException(status_code=400, detail="Escribe el nombre completo")
    username = _clean_username(data.username)
    if username and username != user.get("username") and await _login_taken(username, exclude_id=user_id):
        raise HTTPException(status_code=400, detail=f"El usuario {username} ya existe")
    if not username and user.get("email") == user.get("username"):
        raise HTTPException(status_code=400, detail="Esta cuenta no tiene correo: debe tener un nombre de usuario para entrar")
    update: Dict[str, Any] = {"name": name, "username": username}
    if user.get("email") == user.get("username") and username:
        update["email"] = username  # cuenta sin correo: el usuario también es su identificador
    await db.users.update_one({"id": user_id}, {"$set": update})
    return {"message": f"Usuario actualizado: {name}", "name": name, "username": username}


class UserPasswordReset(BaseModel):
    new_password: str


@api_router.put("/users/{user_id}/password")
async def reset_user_password(user_id: str, data: UserPasswordReset, current_user: dict = Depends(require_roles([UserRole.ADMIN], strict=True))):
    """El admin pone una nueva contraseña a un usuario (p. ej. cuando la olvida)."""
    pwd = data.new_password or ""
    if len(pwd) < 6:
        raise HTTPException(status_code=400, detail="La contraseña debe tener al menos 6 caracteres")
    user = await db.users.find_one({"id": user_id}, {"_id": 0, "id": 1, "name": 1})
    if not user:
        raise HTTPException(status_code=404, detail="Usuario no encontrado")
    now = datetime.now(timezone.utc).isoformat()
    await db.users.update_one({"id": user_id}, {"$set": {
        "password": hash_password(pwd),
        "password_reset_at": now,
        "password_reset_by": current_user["id"],
    }})
    logger.info(f"[users] contraseña restablecida para {user_id} por {current_user['id']}")
    return {"message": f"Contraseña actualizada para {user['name']}"}


class UserRolesUpdate(BaseModel):
    tecnico_roles: List[str] = []  # ['lavado','ceramico','polarizado','ppf','accesorios','latoneria_pintura','detailing']

@api_router.put("/users/{user_id}/tecnico-roles")
async def update_user_tecnico_roles(user_id: str, data: UserRolesUpdate, current_user: dict = Depends(require_roles([UserRole.ADMIN], strict=True))):
    roles = [r.strip() for r in data.tecnico_roles if r.strip()]
    res = await db.users.update_one({"id": user_id}, {"$set": {"tecnico_roles": roles}})
    if res.matched_count == 0:
        raise HTTPException(status_code=404, detail="Usuario no encontrado")
    return {"message": "Roles actualizados", "tecnico_roles": roles}


# ==================== INVENTORY: TRANSFERIR ENTRE SEDES ====================
class TransferSede(BaseModel):
    target_sede_id: str
    reason: Optional[str] = None

@api_router.post("/inventory/{item_id}/transfer-sede")
async def transfer_inventory_sede(item_id: str, data: TransferSede, current_user: dict = Depends(require_roles([UserRole.ADMIN, UserRole.CORTE, UserRole.COORDINADOR]))):
    item = await db.inventory.find_one({"id": item_id}, {"_id": 0})
    if not item:
        raise HTTPException(status_code=404, detail="Artículo no encontrado")
    target_sede = await db.sedes.find_one({"id": data.target_sede_id}, {"_id": 0})
    if not target_sede:
        raise HTTPException(status_code=404, detail="Sede destino no encontrada")
    prev_sede_id = item.get("sede_id")
    if prev_sede_id == data.target_sede_id:
        raise HTTPException(status_code=400, detail="El artículo ya está en esa sede")
    await db.inventory.update_one(
        {"id": item_id},
        {"$set": {"sede_id": data.target_sede_id, "sede_nombre": target_sede["nombre"], "updated_at": datetime.now(timezone.utc).isoformat()}}
    )
    await db.inventory_movements.insert_one({
        "id": str(uuid.uuid4()),
        "inventory_item_id": item_id,
        "type": "transfer_sede",
        "metros": None,
        "cantidad": None,
        "from_sede_id": prev_sede_id,
        "to_sede_id": data.target_sede_id,
        "to_sede_nombre": target_sede["nombre"],
        "reason": data.reason or "Movimiento entre sedes",
        "user_id": current_user["id"],
        "user_name": current_user.get("name") or current_user.get("email"),
        "created_at": datetime.now(timezone.utc).isoformat(),
    })
    return {"message": "Artículo transferido", "to_sede": target_sede["nombre"]}


# ==================== USERS: SEDE ASSIGNMENT ====================
class UserSedeUpdate(BaseModel):
    sede_id: Optional[str] = None

@api_router.put("/users/{user_id}/sede")
async def update_user_sede(user_id: str, data: UserSedeUpdate, current_user: dict = Depends(require_roles([UserRole.ADMIN], strict=True))):
    sede_name = None
    if data.sede_id:
        sede = await db.sedes.find_one({"id": data.sede_id}, {"_id": 0})
        if not sede:
            raise HTTPException(status_code=404, detail="Sede no encontrada")
        sede_name = sede["nombre"]
    res = await db.users.update_one(
        {"id": user_id},
        {"$set": {"sede_id": data.sede_id, "sede_nombre": sede_name}}
    )
    if res.matched_count == 0:
        raise HTTPException(status_code=404, detail="Usuario no encontrado")
    return {"message": "Sede del usuario actualizada", "sede_nombre": sede_name}


# ==================== ORDERS ENDPOINTS ====================
@api_router.post("/orders", response_model=OrderResponse)
async def create_order(order: OrderCreate, current_user: dict = Depends(require_roles([UserRole.ADMIN, UserRole.ASESOR, UserRole.COORDINADOR]))):
    """Step 1: Create new appointment - Status: AGENDADO"""
    # Prioridad y postventa también se autorizan con el PIN personal de quien agenda (desde el 11-dic-2026)
    if order.is_priority:
        await _check_own_pin(current_user["id"], order.authorization_code, "agendar por prioridad")
    elif order.is_postventa and order.authorization_code is not None:
        await _check_own_pin(current_user["id"], order.authorization_code, "agendar la postventa")
    else:
        # La cita se confirma con el PIN personal de quien la agenda
        await _check_own_pin(current_user["id"], order.confirmation_pin, "confirmar la cita")

    # "Sin pago" solo se permite en servicios de postventa, y siempre vale 0
    if any(s.no_charge for s in order.services):
        if not order.is_postventa:
            raise HTTPException(status_code=400, detail="Solo los servicios de postventa pueden marcarse sin pago")
        for s in order.services:
            if s.no_charge:
                s.price = 0
    
    # Un asesor solo agenda sus propios leads de Callbell
    if order.callbell_uuid and current_user.get("role") == UserRole.ASESOR.value:
        owner = await db.callbell_leads.find_one({"uuid": order.callbell_uuid}, {"_id": 0, "advisor_id": 1})
        if owner and owner.get("advisor_id") not in (None, current_user["id"]):
            raise HTTPException(status_code=403, detail="Ese cliente del bot es de otro asesor")

    # Postventa: máx. 2 por franja y sin agenda los sábados
    if order.is_postventa:
        await _check_postventa_slot(order.date, None if order.is_priority else order.time_slot)

    # Block duplicate: same plate + same date (excluding desistimiento and postventa)
    # Postventa/Garantía sí permite múltiples órdenes para misma placa+fecha si fuera necesario
    if order.sin_placa:
        # Auto nuevo sin placa: placa provisional única SP0001, SP0002… (se cambia por la real cuando la tenga)
        counter = await db.counters.find_one_and_update({"_id": "sin_placa"}, {"$inc": {"seq": 1}}, upsert=True,
                                                        return_document=ReturnDocument.AFTER)
        order.plate = f"SP{int(counter['seq']):04d}"
    elif not (order.plate or "").strip():
        raise HTTPException(status_code=400, detail="Escribe la placa (o marca Auto nuevo sin placa)")
    plate_upper = order.plate.upper()
    if not order.is_postventa:
        existing = await db.orders.find_one({
            "plate": plate_upper,
            "date": order.date,
            "is_postventa": {"$ne": True},
            "status": {"$nin": ["desistimiento"]}
        })
        if existing:
            raise HTTPException(
                status_code=409,
                detail=f"Ya existe una cita para la placa {plate_upper} en la fecha {order.date} (código: {existing.get('order_code', 'N/A')})"
            )
    
    order_id = str(uuid.uuid4())
    order_code = generate_order_code()
    qr_code = generate_qr_code(order_code)
    
    # Descuentos por ítem (antes de IVA), luego el código de descuento sobre lo que queda
    items_disc = _apply_item_discounts(order.services)
    value_after_items = max(float(order.negotiated_value) - items_disc, 0)
    disc_doc = None
    disc_amount = 0.0
    if order.discount_code:
        disc_doc = await _resolve_discount_code(order.discount_code)
        if not disc_doc:
            raise HTTPException(status_code=400, detail="Código de descuento inválido, inactivo, vencido o agotado")
        disc_amount = _compute_discount_amount(
            value_after_items, disc_doc.get("discount_type"), disc_doc.get("discount_value")
        )
    
    # Valor negociado neto (ya con descuentos aplicados)
    net_value = round(max(value_after_items - disc_amount, 0), 2)
    
    # Cita por PRIORIDAD: se agenda con la hora actual de Colombia y se
    # habilita el check-in inmediato (no se aplica gate de scheduled_time).
    if order.is_priority:
        col_now = get_colombia_time()
        scheduled_time = col_now.strftime("%H:%M")
        effective_time_slot = order.time_slot or "prioridad"
    else:
        scheduled_time = await calculate_scheduled_time(order.date, order.time_slot)
        effective_time_slot = order.time_slot
    
    order_doc = {
        "id": order_id,
        "order_code": order_code,
        "qr_code": qr_code,
        "client_name": order.client_name,
        "client_phone": order.client_phone,
        "client_email": order.client_email,
        "client_cedula": order.client_cedula,
        "plate": order.plate.upper(),
        "sin_placa": bool(order.sin_placa),
        "brand": order.brand,
        "model": order.model,
        "year": order.year,
        "color": order.color,
        "date": order.date,
        "time_slot": effective_time_slot,
        "scheduled_time": scheduled_time,  # Hora específica de la cita
        "is_priority": bool(order.is_priority),
        "priority_reason": order.priority_reason if order.is_priority else None,
        "services": [s.model_dump() for s in order.services],
        "negotiated_value": net_value,
        "negotiated_value_before_discount": float(order.negotiated_value),
        "items_discount_amount": items_disc or None,
        "final_value": None,
        "status": OrderStatus.AGENDADO.value,
        "notes": order.notes,
        # Empty fields for later steps
        "signature_url": None,
        "risk_agreement_accepted": False,
        "ingreso_at": None,
        "inspection_photos": [],
        "inspection_video_url": None,
        "inspection_notes": None,
        "inspection_at": None,
        "assigned_technician_id": None,
        "assigned_technician_name": None,
        "service_time_minutes": None,
        "assigned_at": None,
        "service_started_at": None,
        "service_completed_at": None,
        "technician_notes": None,
        "payment_method": None,
        "payment_reference": None,
        "discount_code": disc_doc.get("code") if disc_doc else None,
        "discount_amount": disc_amount if disc_doc else None,
        "discount_type": disc_doc.get("discount_type") if disc_doc else None,
        "discount_value": disc_doc.get("discount_value") if disc_doc else None,
        "discount_applied_at": datetime.now(timezone.utc).isoformat() if disc_doc else None,
        "discount_applied_stage": "appointment" if disc_doc else None,
        "paid_at": None,
        "delivery_photo_url": None,
        "delivered_at": None,
        # Postventa
        "is_postventa": bool(order.is_postventa),
        "postventa_type": order.postventa_type if order.is_postventa else None,
        "postventa_motivo": order.postventa_motivo if order.is_postventa else None,
        "original_order_id": order.original_order_id if order.is_postventa else None,
        "created_by": current_user["id"],
        "created_by_name": current_user.get("name") or current_user.get("email"),
        "created_by_role": current_user.get("role"),
        "created_at": datetime.now(timezone.utc).isoformat(),
        "updated_at": None
    }
    await db.orders.insert_one(order_doc)
    if order.callbell_uuid:
        lead_doc = await db.callbell_leads.find_one({"uuid": order.callbell_uuid}, {"_id": 0, "advisor_id": 1, "advisor_name": 1,
                                                                                    "attended_by_name": 1, "assigned_name": 1}) or {}
        await db.callbell_leads.update_one({"uuid": order.callbell_uuid}, {"$set": {
            "status": "agendado", "order_id": order_id, "order_code": order_code,
            "order_date": order.date, "order_time": scheduled_time,
            # Un lead sin asesor queda del asesor que lo agendó
            "advisor_id": lead_doc.get("advisor_id") or current_user["id"],
            "advisor_name": lead_doc.get("advisor_name") if lead_doc.get("advisor_id") else current_user.get("name"),
            "updated_at": datetime.now(timezone.utc).isoformat()}})
        await db.orders.update_one({"id": order_id}, {"$set": {
            "source": "callbell", "callbell_uuid": order.callbell_uuid,
            "advisor_id": lead_doc.get("advisor_id") or current_user["id"],
            "callbell_attended_by": lead_doc.get("attended_by_name"), "callbell_assigned_name": lead_doc.get("assigned_name")}})
    
    # Incrementar contador de uso del código de descuento
    if disc_doc:
        try:
            await db.discount_codes.update_one(
                {"code": disc_doc["code"]},
                {"$inc": {"usage_count": 1}, "$set": {"last_used_at": datetime.now(timezone.utc).isoformat()}}
            )
        except Exception as _e:
            logger.warning(f"[discount] no se pudo incrementar uso de {disc_doc.get('code')}: {_e}")
    
    try:
        await _link_records_to_order(order_doc["id"], current_user)
    except Exception as e:
        logger.error(f"[calidad] vincular registros a la cita {order_doc.get('id')}: {e}")
    return OrderResponse(**{k: v for k, v in order_doc.items() if k != "_id"})

async def _advisor_orders_filter(user: dict) -> Optional[dict]:
    """Un asesor solo ve sus propias citas: las que agendó él o las de sus clientes del bot de Callbell.
    Administradores, coordinadores y demás roles ven todas (devuelve None)."""
    if user.get("role") != UserRole.ASESOR.value:
        return None
    uuids = [l["uuid"] async for l in db.callbell_leads.find({"advisor_id": user["id"]}, {"_id": 0, "uuid": 1}) if l.get("uuid")]
    conds: List[dict] = [{"created_by": user["id"]}, {"advisor_id": user["id"]}]
    if uuids:
        conds.append({"callbell_uuid": {"$in": uuids}})
    return {"$or": conds}


@api_router.get("/orders", response_model=List[OrderResponse])
async def get_orders(status: Optional[str] = None, date: Optional[str] = None, current_user: dict = Depends(get_current_user)):  # noqa: F811
    query = {}
    if status:
        query["status"] = status
    if date:
        query["date"] = date
    
    # Technicians only see their assigned orders (legacy assigned_technician_id OR route_slots)
    if current_user["role"] == "tecnico":
        query["$or"] = [
            {"assigned_technician_id": current_user["id"]},
            {"assigned_technician_2_id": current_user["id"]},
            {"assigned_technicians.id": current_user["id"]},
            {"route_slots.technician_id": current_user["id"]},
        ]
    own = await _advisor_orders_filter(current_user)
    if own:
        query = {"$and": [query, own]} if query else own
    
    orders = await db.orders.find(query, {"_id": 0}).sort("created_at", -1).to_list(1000)
    return [OrderResponse(**o) for o in orders]

@api_router.get("/orders/{order_id}", response_model=OrderResponse)
async def get_order(order_id: str, current_user: dict = Depends(get_current_user)):
    order = await db.orders.find_one({"id": order_id}, {"_id": 0})
    if not order:
        raise HTTPException(status_code=404, detail="Orden no encontrada")
    return OrderResponse(**order)

@api_router.get("/orders/code/{order_code}", response_model=OrderResponse)
async def get_order_by_code(order_code: str, current_user: dict = Depends(get_current_user)):
    """Get order by QR code or order code for check-in"""
    order = await db.orders.find_one({"order_code": order_code.upper()}, {"_id": 0})
    if not order:
        raise HTTPException(status_code=404, detail="Orden no encontrada")
    return OrderResponse(**order)

# ==================== NOTIFICATION ENDPOINTS ====================
def generate_appointment_email_html(order: dict) -> str:
    """Generate HTML email for appointment confirmation"""
    services_list = ""
    for svc in order.get("services", []):
        svc_name = svc.get("description", svc.get("service", "Servicio"))
        svc_price = svc.get("price", 0)
        parts = svc.get("parts", [])
        parts_text = f" ({', '.join(parts)})" if parts else ""
        services_list += f"<li>{svc_name}{parts_text} - ${svc_price:,.0f}</li>"
    
    return f"""
    <!DOCTYPE html>
    <html>
    <head>
        <meta charset="UTF-8">
        <style>
            body {{ font-family: Arial, sans-serif; background-color: #1a1a2e; color: #ffffff; margin: 0; padding: 20px; }}
            .container {{ max-width: 600px; margin: 0 auto; background-color: #16213e; border-radius: 10px; padding: 30px; }}
            .header {{ text-align: center; border-bottom: 2px solid #0f3460; padding-bottom: 20px; margin-bottom: 20px; }}
            .logo {{ color: #00d9ff; font-size: 28px; font-weight: bold; }}
            .code-box {{ background: linear-gradient(135deg, #0f3460, #1a1a2e); border: 2px solid #00d9ff; border-radius: 10px; padding: 20px; text-align: center; margin: 20px 0; }}
            .order-code {{ font-size: 32px; font-family: monospace; color: #00d9ff; letter-spacing: 3px; }}
            .scheduled-time {{ font-size: 24px; color: #00d9ff; margin-top: 10px; }}
            .info-section {{ background-color: #0f3460; border-radius: 8px; padding: 15px; margin: 15px 0; }}
            .info-label {{ color: #888; font-size: 12px; text-transform: uppercase; }}
            .info-value {{ color: #fff; font-size: 16px; margin-top: 5px; }}
            .services-list {{ list-style: none; padding: 0; }}
            .services-list li {{ padding: 8px 0; border-bottom: 1px solid #0f3460; }}
            .total {{ font-size: 20px; color: #00d9ff; text-align: right; margin-top: 15px; }}
            .footer {{ text-align: center; margin-top: 30px; color: #666; font-size: 12px; }}
            .qr-note {{ background-color: #0f3460; padding: 15px; border-radius: 8px; text-align: center; margin-top: 20px; }}
        </style>
    </head>
    <body>
        <div class="container">
            <div class="header">
                <div class="logo">Polarizados Manager</div>
                <p>Confirmación de Cita</p>
            </div>
            
            <div class="code-box">
                <div class="info-label">Código de su cita</div>
                <div class="order-code">{order.get('order_code', 'N/A')}</div>
                {f'<div class="scheduled-time">Hora: {order.get("scheduled_time", "")}</div>' if order.get('scheduled_time') else ''}
            </div>
            
            <div class="info-section">
                <div class="info-label">Cliente</div>
                <div class="info-value">{order.get('client_name', 'N/A')}</div>
            </div>
            
            <div class="info-section">
                <div class="info-label">Vehículo</div>
                <div class="info-value">{order.get('plate', 'N/A')} - {order.get('brand', '')} {order.get('model', '')}</div>
            </div>
            
            <div class="info-section">
                <div class="info-label">Fecha y Hora</div>
                <div class="info-value">{order.get('date', 'N/A')} {order.get('scheduled_time', '')}</div>
            </div>
            
            <div class="info-section">
                <div class="info-label">Servicios</div>
                <ul class="services-list">
                    {services_list}
                </ul>
                <div class="total">Total: ${order.get('negotiated_value', 0):,.0f}</div>
            </div>
            
            <div class="qr-note">
                <p>Presente este código o el QR al momento de ingresar</p>
                <p><strong>El check-in estará disponible a partir de las {order.get('scheduled_time', 'hora indicada')}</strong></p>
            </div>
            
            <div class="footer">
                <p>Polarizados Manager - Servicio de Calidad</p>
                <p>Este es un correo automático, por favor no responda</p>
            </div>
        </div>
    </body>
    </html>
    """

def generate_whatsapp_message(order: dict) -> str:
    """Generate WhatsApp message text for appointment"""
    services_text = ""
    for svc in order.get("services", []):
        svc_name = svc.get("description", svc.get("service", "Servicio"))
        parts = svc.get("parts", [])
        parts_text = f" ({', '.join(parts)})" if parts else ""
        services_text += f"• {svc_name}{parts_text}\n"
    qr_url = public_qr_url(order.get("order_code", ""))
    qr_line = f"\n🔳 Tu QR de la cita: {qr_url}" if qr_url else ""
    
    message = f"""🚗 *Polarizados Manager - Confirmación de Cita*

📋 *Código de Cita:* {order.get('order_code', 'N/A')}

👤 *Cliente:* {order.get('client_name', 'N/A')}
🚙 *Vehículo:* {order.get('plate', 'N/A')} - {order.get('brand', '')} {order.get('model', '')}

📅 *Fecha:* {order.get('date', 'N/A')}
⏰ *Hora:* {order.get('scheduled_time', 'Por confirmar')}

🔧 *Servicios:*
{services_text}
💰 *Total:* ${order.get('negotiated_value', 0):,.0f}

📱 Presente este código al momento de ingresar.{qr_line}
✅ El check-in estará disponible a partir de las {order.get('scheduled_time', 'hora indicada')}

_Polarizados Manager - Servicio de Calidad_"""
    
    return message

async def _log_notification(order_id: str, channel: str, to: str, success: bool, user: dict, error: str = None):
    """Registra en la orden cada envío de la cita (correo) o apertura de WhatsApp."""
    now = datetime.now(timezone.utc).isoformat()
    entry = {"channel": channel, "to": to, "success": success, "at": now,
             "by": user.get("name") or user.get("email"), "error": error}
    update = {"$push": {"notifications_log": {"$each": [entry], "$slice": -20}}}
    if success:
        update["$set"] = {f"last_{channel}_at": now, f"last_{channel}_to": to}
    await db.orders.update_one({"id": order_id}, update)


@api_router.get("/notifications/appointments")
async def list_appointment_notifications(
    q: Optional[str] = None,
    current_user: dict = Depends(require_roles([UserRole.ADMIN, UserRole.ASESOR, UserRole.COORDINADOR])),
):
    """Citas agendadas para reenviar la notificación o corregir el contacto.
    Sin búsqueda: citas de hoy en adelante. Con búsqueda: código, placa, cliente, teléfono o correo."""
    query: Dict[str, Any] = {"status": OrderStatus.AGENDADO.value}
    term = (q or "").strip()
    if term:
        rx = {"$regex": re.escape(term), "$options": "i"}
        query["$or"] = [{"order_code": rx}, {"plate": rx}, {"client_name": rx},
                        {"client_phone": rx}, {"client_email": rx}]
    else:
        query["date"] = {"$gte": get_colombia_time().strftime("%Y-%m-%d")}
    own = await _advisor_orders_filter(current_user)
    if own:
        query = {"$and": [query, own]}
    fields = {"_id": 0, "id": 1, "order_code": 1, "plate": 1, "brand": 1, "model": 1, "client_name": 1,
              "client_phone": 1, "client_email": 1, "date": 1, "scheduled_time": 1, "time_slot": 1,
              "status": 1, "is_postventa": 1, "notifications_log": 1,
              "last_email_at": 1, "last_email_to": 1, "last_whatsapp_at": 1, "last_whatsapp_to": 1}
    return await db.orders.find(query, fields).sort([("date", 1), ("scheduled_time", 1)]).to_list(300)


class UpdateClientContact(BaseModel):
    client_phone: Optional[str] = None
    client_email: Optional[EmailStr] = None
    reason: Optional[str] = None


@api_router.patch("/orders/{order_id}/client-contact")
async def update_client_contact(
    order_id: str,
    data: UpdateClientContact,
    current_user: dict = Depends(require_roles([UserRole.ADMIN, UserRole.ASESOR, UserRole.COORDINADOR])),
):
    """Corrige el teléfono y/o el correo del cliente en la cita."""
    order = await db.orders.find_one({"id": order_id}, {"_id": 0})
    if not order:
        raise HTTPException(status_code=404, detail="Orden no encontrada")
    changes: Dict[str, Any] = {}
    if data.client_phone is not None:
        phone = data.client_phone.strip()
        digits = "".join(ch for ch in phone if ch.isdigit())
        if not 7 <= len(digits) <= 15:
            raise HTTPException(status_code=400, detail="Teléfono inválido")
        if phone != (order.get("client_phone") or ""):
            changes["client_phone"] = phone
    if data.client_email is not None:
        email = str(data.client_email).strip().lower()
        if email != (order.get("client_email") or "").lower():
            changes["client_email"] = email
    if not changes:
        return {"message": "Sin cambios", "order": order}

    now = datetime.now(timezone.utc).isoformat()
    await db.orders.update_one({"id": order_id}, {"$set": {**changes, "updated_at": now}})
    await log_order_history(
        order_id, "CONTACTO_ACTUALIZADO",
        order.get("status"), order.get("status"),
        current_user["id"], current_user["name"],
        {"reason": data.reason,
         **{f"old_{k}": order.get(k) for k in changes},
         **{f"new_{k}": v for k, v in changes.items()}},
    )
    updated = await db.orders.find_one({"id": order_id}, {"_id": 0})
    return {"message": "Contacto actualizado", "order": updated}


@api_router.post("/notifications/send")
async def send_notification(data: NotificationRequest, current_user: dict = Depends(require_roles([UserRole.ADMIN, UserRole.ASESOR, UserRole.COORDINADOR]))):
    """Send appointment notification via WhatsApp and/or Email"""
    order = await db.orders.find_one({"id": data.order_id}, {"_id": 0})
    if not order:
        raise HTTPException(status_code=404, detail="Orden no encontrada")
    
    results = {"whatsapp": None, "email": None}
    
    # Generate WhatsApp link
    if data.send_whatsapp:
        phone = data.phone or order.get("client_phone", "")
        if phone:
            # Clean phone number (remove spaces, dashes, etc.)
            clean_phone = ''.join(filter(str.isdigit, phone))
            # Add Colombia country code if not present
            if not clean_phone.startswith('57') and len(clean_phone) == 10:
                clean_phone = '57' + clean_phone
            
            message = generate_whatsapp_message(order)
            # URL encode the message
            import urllib.parse
            encoded_message = urllib.parse.quote(message)
            whatsapp_url = f"https://wa.me/{clean_phone}?text={encoded_message}"
            results["whatsapp"] = {"success": True, "url": whatsapp_url}
            await _log_notification(order["id"], "whatsapp", clean_phone, True, current_user)
        else:
            results["whatsapp"] = {"success": False, "error": "Número de teléfono no proporcionado"}
    
    # Send Email
    if data.send_email:
        email = data.email or order.get("client_email")
        if email and RESEND_API_KEY:
            try:
                html_content = build_appointment_confirmation_html(order, qr_cid="qr-code")
                params = {
                    "from": SENDER_EMAIL,
                    "to": [email],
                    "subject": f"¡Tu cita está confirmada! #{order.get('order_code', '')} · PolarizadosYA!",
                    "html": html_content,
                    "attachments": [*appointment_qr_attachments(order.get('order_code', ''), cid="qr-code"), *brand_attachments()],
                }
                email_result = await asyncio.to_thread(resend.Emails.send, params)
                results["email"] = {"success": True, "email_id": email_result.get("id"), "sent_to": email}
                await _log_notification(order["id"], "email", email, True, current_user)
            except Exception as e:
                logger.error(f"Failed to send email: {str(e)}")
                results["email"] = {"success": False, "error": str(e)}
                await _log_notification(order["id"], "email", email, False, current_user, str(e)[:200])
        elif not email:
            results["email"] = {"success": False, "error": "Email no proporcionado"}
        elif not RESEND_API_KEY:
            results["email"] = {"success": False, "error": "Servicio de email no configurado"}
    
    return {"message": "Notificación procesada", "results": results}

@api_router.get("/public/qr/{code}.png")
async def public_appointment_qr(code: str):
    """Imagen del QR de una cita (enlace de respaldo en el correo). Solo codifica el código recibido."""
    norm = (code or "").strip().upper()
    if not re.fullmatch(r"[A-Z0-9-]{4,20}", norm):
        raise HTTPException(status_code=404, detail="Código inválido")
    return FastAPIResponse(content=qr_png_bytes(norm), media_type="image/png",
                    headers={"Cache-Control": "public, max-age=86400"})


@api_router.get("/notifications/whatsapp-url/{order_id}")
async def get_whatsapp_url(order_id: str, current_user: dict = Depends(get_current_user)):
    """Get WhatsApp URL for an order"""
    order = await db.orders.find_one({"id": order_id}, {"_id": 0})
    if not order:
        raise HTTPException(status_code=404, detail="Orden no encontrada")
    
    phone = order.get("client_phone", "")
    if not phone:
        raise HTTPException(status_code=400, detail="El cliente no tiene número de teléfono")
    
    clean_phone = ''.join(filter(str.isdigit, phone))
    if not clean_phone.startswith('57') and len(clean_phone) == 10:
        clean_phone = '57' + clean_phone
    
    message = generate_whatsapp_message(order)
    import urllib.parse
    encoded_message = urllib.parse.quote(message)
    whatsapp_url = f"https://wa.me/{clean_phone}?text={encoded_message}"
    
    return {"url": whatsapp_url}

# ==================== INSPECTION PHOTO EMAIL ====================
def _compress_data_url_image(data_url: str, max_dim: int = 1280, quality: int = 70) -> Optional[bytes]:
    """Compress a base64 data URL image and return JPEG bytes.
    Returns None on any failure. Max dimension defaults to 1280px and 70% JPEG quality.
    """
    try:
        from PIL import Image
        if not data_url or "," not in data_url:
            return None
        header, b64 = data_url.split(",", 1)
        raw = base64.b64decode(b64)
        img = Image.open(BytesIO(raw))
        # Convert RGBA / P modes to RGB for JPEG
        if img.mode in ("RGBA", "P", "LA"):
            img = img.convert("RGB")
        # Resize if any dim > max_dim
        w, h = img.size
        if max(w, h) > max_dim:
            ratio = max_dim / max(w, h)
            img = img.resize((int(w * ratio), int(h * ratio)), Image.LANCZOS)
        out = BytesIO()
        img.save(out, format="JPEG", quality=quality, optimize=True)
        return out.getvalue()
    except Exception as e:
        logger.warning(f"Image compression failed: {e}")
        return None


class InspectionPhotosNotification(BaseModel):
    order_id: str
    additional_recipients: Optional[List[EmailStr]] = None  # Allow asesor to add extra recipients


@api_router.post("/orders/{order_id}/send-inspection-photos")
async def send_inspection_photos(
    order_id: str,
    payload: Optional[InspectionPhotosNotification] = None,
    current_user: dict = Depends(require_roles([UserRole.ADMIN, UserRole.ASESOR, UserRole.COORDINADOR, UserRole.CALIDAD]))
):
    """Send inspection 360° photos (compressed) to client + coordinators by email."""
    order = await db.orders.find_one({"id": order_id}, {"_id": 0})
    if not order:
        raise HTTPException(status_code=404, detail="Orden no encontrada")
    if not RESEND_API_KEY:
        raise HTTPException(status_code=500, detail="Servicio de email no configurado")
    
    photos = order.get("inspection_photos") or []
    if not photos:
        raise HTTPException(status_code=400, detail="La orden no tiene fotos de inspección")
    
    # Build recipient list
    recipients = set()
    if order.get("client_email"):
        recipients.add(order["client_email"])
    # All coordinators receive a copy
    coord_users = await db.users.find({"role": UserRole.COORDINADOR.value}, {"_id": 0, "email": 1}).to_list(50)
    for u in coord_users:
        if u.get("email"):
            recipients.add(u["email"])
    if payload and payload.additional_recipients:
        for e in payload.additional_recipients:
            recipients.add(str(e))
    
    if not recipients:
        raise HTTPException(status_code=400, detail="No hay destinatarios (cliente sin email y sin coordinadores)")
    
    # Compress photos (run in thread pool to avoid blocking event loop)
    def _compress_all():
        out = []
        for idx, p in enumerate(photos):
            data = _compress_data_url_image(p, max_dim=1280, quality=70)
            if data:
                out.append({"filename": f"foto_{idx+1:02d}.jpg", "content": list(data)})
        return out
    
    attachments = await asyncio.to_thread(_compress_all)
    if not attachments:
        raise HTTPException(status_code=500, detail="No se pudieron procesar las fotos")
    
    # Build HTML body
    services_text = ", ".join([
        (s.get("description") or s.get("service") or "Servicio") for s in (order.get("services") or [])
    ])
    html = f"""
<div style="font-family: Arial, sans-serif; max-width:600px; margin:0 auto; color:#222;">
  <div style="background:#1e1e32; color:#fff; padding:16px 20px;">
    <h2 style="margin:0;">Polarizados Manager — Revisión 360°</h2>
  </div>
  <div style="padding:20px;">
    <p>Hola,</p>
    <p>Adjuntamos las fotos del estado de ingreso del vehículo de la revisión 360°.</p>
    <table style="width:100%; border-collapse:collapse; margin:16px 0;">
      <tr><td style="padding:6px 0;"><b>Código de Orden:</b></td><td>{order.get('order_code','N/A')}</td></tr>
      <tr><td style="padding:6px 0;"><b>Cliente:</b></td><td>{order.get('client_name','N/A')}</td></tr>
      <tr><td style="padding:6px 0;"><b>Vehículo:</b></td><td>{order.get('plate','N/A')} — {order.get('brand','')} {order.get('model','')}</td></tr>
      <tr><td style="padding:6px 0;"><b>Servicios:</b></td><td>{services_text}</td></tr>
      <tr><td style="padding:6px 0;"><b>Fotos adjuntas:</b></td><td>{len(attachments)}</td></tr>
    </table>
    <p style="font-size:13px; color:#666;">Las fotos fueron comprimidas para envío por correo. Los originales en alta calidad están almacenados en el sistema.</p>
    <hr style="border:none;border-top:1px solid #eee;margin:20px 0;">
    <p style="font-size:12px;color:#888;">Polarizados Manager — Notificación automática</p>
  </div>
</div>
""".strip()
    
    # Prepare resend attachments (base64-encoded content)
    resend_attachments = []
    for a in attachments:
        resend_attachments.append({
            "filename": a["filename"],
            "content": base64.b64encode(bytes(a["content"])).decode("ascii"),
        })
    
    # Resend has a per-email size limit (~25-40MB). Truncate if needed.
    MAX_ATTACHMENTS = 20
    if len(resend_attachments) > MAX_ATTACHMENTS:
        resend_attachments = resend_attachments[:MAX_ATTACHMENTS]
    
    try:
        params = {
            "from": SENDER_EMAIL,
            "to": list(recipients),
            "subject": f"Revisión 360° - {order.get('plate','N/A')} - Orden #{order.get('order_code','')}",
            "html": html,
            "attachments": resend_attachments,
        }
        email_result = await asyncio.to_thread(resend.Emails.send, params)
        # Log history
        await log_order_history(
            order_id, "FOTOS_ENVIADAS_EMAIL",
            order.get("status",""), order.get("status",""),
            current_user["id"], current_user["name"],
            {"recipients": list(recipients), "photos_sent": len(resend_attachments)}
        )
        return {
            "message": "Fotos enviadas por correo",
            "recipients": list(recipients),
            "photos_sent": len(resend_attachments),
            "email_id": email_result.get("id") if isinstance(email_result, dict) else None,
        }
    except Exception as e:
        logger.error(f"Failed to send inspection photos email: {e}")
        raise HTTPException(status_code=500, detail=f"Error al enviar correo: {str(e)}")

# Step 2: Ingreso - Check-in and approval
def get_colombia_time():
    """Get current time in Colombia (UTC-5)"""
    utc_now = datetime.now(timezone.utc)
    colombia_offset = timedelta(hours=-5)
    colombia_tz = timezone(colombia_offset)
    return utc_now.astimezone(colombia_tz)

def get_slot_start_time(slot_id: str, date_str: str):
    """Get the start time of a time slot based on day and slot ID"""
    date_obj = datetime.strptime(date_str, "%Y-%m-%d")
    day_of_week = date_obj.weekday()  # 0=Monday, 6=Sunday
    
    if day_of_week == 6:  # Domingo - cerrado
        return None
    
    config = TIME_SLOTS_CONFIG["saturday"] if day_of_week == 5 else TIME_SLOTS_CONFIG["weekday"]
    
    for slot in config["slots"]:
        if slot["id"] == slot_id:
            hour, minute = map(int, slot["start"].split(":"))
            return datetime(date_obj.year, date_obj.month, date_obj.day, hour, minute, 
                          tzinfo=timezone(timedelta(hours=-5)))
    return None

def get_slot_info(slot_id: str, date_str: str):
    """Get slot configuration (start, end, capacity) based on day and slot ID"""
    date_obj = datetime.strptime(date_str, "%Y-%m-%d")
    day_of_week = date_obj.weekday()
    
    if day_of_week == 6:
        return None
    
    config = TIME_SLOTS_CONFIG["saturday"] if day_of_week == 5 else TIME_SLOTS_CONFIG["weekday"]
    
    for slot in config["slots"]:
        if slot["id"] == slot_id:
            return slot
    return None

async def calculate_scheduled_time(date_str: str, slot_id: str):
    """Calculate specific scheduled time.
    
    Rule: each booking is spaced 15 minutes from the previous one in the same slot.
    Picks the next free 15-min boundary at-or-after slot_start (and at-or-after current
    Colombia time if booking is for today). Skips minutes already used by other orders
    in the same slot.
    """
    import math
    slot_info = get_slot_info(slot_id, date_str)
    if not slot_info:
        return None
    
    # Parse slot times
    start_hour, start_min = map(int, slot_info["start"].split(":"))
    end_hour, end_min = map(int, slot_info["end"].split(":"))
    start_total_min = start_hour * 60 + start_min
    end_total_min = end_hour * 60 + end_min
    
    INTERVAL_MIN = 1  # Citas separadas de 1 en 1 minuto (modo agendamiento ágil)
    LEAD_MIN = 1      # La cita debe estar al menos 1 minuto en el futuro
    
    # Determine earliest acceptable minute (relative to day)
    earliest_min = start_total_min
    now_colombia = get_colombia_time()
    today_str = now_colombia.strftime("%Y-%m-%d")
    if date_str == today_str:
        current_total_min = now_colombia.hour * 60 + now_colombia.minute + LEAD_MIN
        if current_total_min > start_total_min:
            earliest_min = current_total_min
    
    # Get all scheduled_time values already used in this slot
    cursor = db.orders.find(
        {"date": date_str, "time_slot": slot_id, "status": {"$nin": ["desistimiento"]}},
        {"_id": 0, "scheduled_time": 1}
    )
    taken = set()
    async for o in cursor:
        st = o.get("scheduled_time")
        if not st:
            continue
        try:
            hh, mm = map(int, st.split(":"))
            taken.add(hh * 60 + mm)
        except ValueError:
            continue
    
    # Walk forward in 15-min steps starting from earliest_min until we find a free slot
    candidate = earliest_min
    safety_limit = 1000  # avoid infinite loop
    while candidate < end_total_min and safety_limit > 0:
        if candidate not in taken:
            break
        candidate += INTERVAL_MIN
        safety_limit -= 1
    
    if candidate >= end_total_min:
        # Fallback: place at end - interval (over-capacity)
        candidate = end_total_min - INTERVAL_MIN
    
    h = int(candidate // 60)
    m = int(candidate % 60)
    return f"{h:02d}:{m:02d}"

def validate_checkin_time(order_date: str, scheduled_time: str):
    """
    Validate if check-in can be performed based on scheduled time.
    Returns (can_checkin: bool, message: str, time_remaining: str or None, scheduled_time: str)
    """
    now_colombia = get_colombia_time()
    today_str = now_colombia.strftime("%Y-%m-%d")
    
    # Check if the appointment date is today
    if order_date != today_str:
        order_date_obj = datetime.strptime(order_date, "%Y-%m-%d")
        if order_date_obj.date() > now_colombia.date():
            return False, f"La cita es para el {order_date}. Debe esperar hasta ese día.", None, scheduled_time
        else:
            # Past date - allow checkin
            return True, None, None, scheduled_time
    
    if not scheduled_time:
        return True, None, None, scheduled_time
    
    # Parse scheduled time
    sched_hour, sched_min = map(int, scheduled_time.split(":"))
    scheduled_datetime = now_colombia.replace(hour=sched_hour, minute=sched_min, second=0, microsecond=0)
    
    # Check if current time is before scheduled time
    if now_colombia < scheduled_datetime:
        time_diff = scheduled_datetime - now_colombia
        total_seconds = int(time_diff.total_seconds())
        hours, remainder = divmod(total_seconds, 3600)
        minutes, seconds = divmod(remainder, 60)
        
        if hours > 0:
            time_remaining = f"{hours}h {minutes}m"
        else:
            time_remaining = f"{minutes} minutos"
        
        return False, f"Su cita es a las {scheduled_time}. Debe esperar.", time_remaining, scheduled_time
    
    return True, None, None, scheduled_time

@api_router.post("/orders/checkin")
async def checkin_order(data: CheckInRequest, current_user: dict = Depends(require_roles([UserRole.ADMIN, UserRole.ASESOR, UserRole.COORDINADOR, UserRole.CALIDAD]))):
    """Check-in with QR code, order code or plate - validates scheduled time"""
    query_value = data.order_code.strip().upper()
    # Sin espacios, guiones ni puntos: "ABC 123" / "abc-123" encuentran la placa ABC123
    compact = re.sub(r"[^A-Z0-9]", "", query_value)
    if not compact:
        raise HTTPException(status_code=400, detail="Ingresa un código de cita o una placa")

    # Try order_code first, then plate (allows asesor to look up vehicles by plate at the door)
    order = await db.orders.find_one({"order_code": {"$in": list({query_value, compact})}}, {"_id": 0})
    if not order:
        # La placa guardada puede tener espacios o guiones: se compara ignorándolos
        plate_rx = {"$regex": "^[\\s.-]*" + "[\\s.-]*".join(re.escape(c) for c in compact) + "[\\s.-]*$", "$options": "i"}
        # Entre las citas AGENDADAS de la placa se prefiere la de hoy, luego la próxima y por último la más reciente;
        # si no hay ninguna agendada se toma la última orden para mostrar en qué estado está.
        agendadas = await db.orders.find(
            {"plate": plate_rx, "status": OrderStatus.AGENDADO.value}, {"_id": 0}
        ).to_list(50)
        if agendadas:
            today = get_colombia_time().strftime("%Y-%m-%d")
            upcoming = sorted((o for o in agendadas if (o.get("date") or "") >= today), key=lambda o: (o.get("date") or "", o.get("scheduled_time") or ""))
            past = sorted((o for o in agendadas if (o.get("date") or "") < today), key=lambda o: o.get("date") or "", reverse=True)
            order = (upcoming or past)[0]
        else:
            order = await db.orders.find_one(
                {"plate": plate_rx, "status": {"$ne": OrderStatus.DESISTIMIENTO.value}},
                {"_id": 0}, sort=[("created_at", -1)]
            )
    if not order:
        raise HTTPException(status_code=404, detail="Orden no encontrada (revisa el código o la placa)")
    if order["status"] != OrderStatus.AGENDADO.value:
        status_labels = {
            "ingresado": "Aprobada (lista para Revisión 360°)",
            "en_revision": "Revisión 360° lista · Técnico por asignar",
            "en_corte": "En Corte de Piezas",
            "asignado": "Asignada a Técnico",
            "en_proceso": "Servicio en proceso",
            "en_calidad": "En control de calidad",
            "servicio_completado": "Servicio Completado",
            "terminado_pagado": "Pagada",
            "entregado": "Entregada",
            "desistimiento": "Desistida",
        }
        current_label = status_labels.get(order["status"], order["status"])
        raise HTTPException(
            status_code=400,
            detail={
                "type": "already_checked_in",
                "message": f"Esta orden ya está {current_label}. No se puede repetir el check-in.",
                "current_status": order["status"],
                "current_status_label": current_label,
                "plate": order.get("plate"),
                "order_code": order.get("order_code"),
                "client_name": order.get("client_name"),
            }
        )
    
    # Validate check-in time based on scheduled time.
    # Citas por PRIORIDAD, o con check-in priorizado por el coordinador o el administrador, entran de inmediato.
    if not order.get("is_priority") and not order.get("checkin_prioritized"):
        scheduled_time = order.get("scheduled_time")
        can_checkin, message, time_remaining, sched_time = validate_checkin_time(order["date"], scheduled_time)
        if not can_checkin:
            raise HTTPException(
                status_code=400, 
                detail={
                    "type": "time_validation",
                    "message": message,
                    "time_remaining": time_remaining,
                    "scheduled_time": sched_time,
                    "slot_time": order["time_slot"],
                    "appointment_date": order["date"]
                }
            )
    
    return OrderResponse(**order)

class PrioritizeCheckin(BaseModel):
    order_code: str
    pin: str
    reason: Optional[str] = None


@api_router.post("/orders/checkin/prioritize")
async def prioritize_checkin(data: PrioritizeCheckin,
                             current_user: dict = Depends(require_roles([UserRole.ADMIN, UserRole.COORDINADOR]))):
    """Priorizar check-in: el coordinador o el administrador autoriza con su PIN personal que una cita agendada
    entre de inmediato, sin esperar la hora de su franja."""
    await _check_own_pin(current_user["id"], data.pin, "priorizar el check-in")
    code = (data.order_code or "").strip().upper()
    compact = re.sub(r"[^A-Z0-9]", "", code)
    if not compact:
        raise HTTPException(status_code=400, detail="Ingresa un código de cita o una placa")
    order = await db.orders.find_one({"order_code": {"$in": list({code, compact})}, "status": OrderStatus.AGENDADO.value}, {"_id": 0})
    if not order:
        plate_rx = {"$regex": "^[\\s.-]*" + "[\\s.-]*".join(re.escape(c) for c in compact) + "[\\s.-]*$", "$options": "i"}
        agendadas = await db.orders.find({"plate": plate_rx, "status": OrderStatus.AGENDADO.value}, {"_id": 0}).to_list(50)
        today = get_colombia_time().strftime("%Y-%m-%d")
        upcoming = sorted((o for o in agendadas if (o.get("date") or "") >= today),
                          key=lambda o: (o.get("date") or "", o.get("scheduled_time") or ""))
        order = (upcoming or sorted(agendadas, key=lambda o: o.get("date") or "", reverse=True) or [None])[0]
    if not order:
        raise HTTPException(status_code=404, detail="No hay una cita agendada con ese código o placa")
    reason = (data.reason or "").strip()[:200] or None
    await db.orders.update_one({"id": order["id"]}, {"$set": {
        "checkin_prioritized": True, "checkin_prioritized_by": current_user["id"],
        "checkin_prioritized_by_name": current_user.get("name"), "checkin_prioritized_reason": reason,
        "checkin_prioritized_at": datetime.now(timezone.utc).isoformat()}})
    logging.getLogger(__name__).info(f"[checkin] {current_user.get('name')} priorizó el check-in de {order.get('plate')}")
    order = await db.orders.find_one({"id": order["id"]}, {"_id": 0})
    return OrderResponse(**order)


@api_router.post("/orders/ingreso-approval")
async def approve_ingreso(data: IngresoApproval, current_user: dict = Depends(require_roles([UserRole.ADMIN, UserRole.ASESOR, UserRole.COORDINADOR, UserRole.CALIDAD]))):
    """Step 2: Approve ingreso with signature, cedula and photo - Status: INGRESADO"""
    order = await db.orders.find_one({"id": data.order_id}, {"_id": 0})
    if not order:
        raise HTTPException(status_code=404, detail="Orden no encontrada")
    if order["status"] != OrderStatus.AGENDADO.value:
        raise HTTPException(status_code=400, detail="La orden debe estar en estado AGENDADO")
    
    # Validate required fields
    if not data.signature_url:
        raise HTTPException(status_code=400, detail="La firma digital es requerida")
    if not data.cedula_number:
        raise HTTPException(status_code=400, detail="El número de cédula es requerido")
    if not data.risk_agreement_accepted:
        raise HTTPException(status_code=400, detail="El acuerdo de riesgo debe ser aceptado")
    if not data.profile_photo_url:
        raise HTTPException(status_code=400, detail="La foto frontal del vehículo es requerida")

    # "Sin pago" solo se permite en servicios de postventa, y siempre vale 0
    if any(svc.no_charge for svc in data.services):
        if not order.get("is_postventa"):
            raise HTTPException(status_code=400, detail="Solo los servicios de postventa pueden marcarse sin pago")
        for svc in data.services:
            if svc.no_charge:
                svc.price = 0
    if data.payment_method == "sin_pago" and not order.get("is_postventa"):
        raise HTTPException(status_code=400, detail="Solo las órdenes de postventa pueden ir sin pago")
    # Porcentaje (opacidad) obligatorio en cada vidrio de polarizado / ultrasecure
    for svc in data.services:
        if svc.parts and _requires_percentage(svc):
            missing = [p for p in svc.parts if not str((svc.part_percentages or {}).get(p) or "").strip()
                       or str((svc.part_percentages or {}).get(p)).strip().upper() == "N/A"]
            if missing:
                names = [PART_NAMES.get(p, p.replace("_", " ")) for p in missing]
                raise HTTPException(status_code=400, detail=f"Falta el porcentaje de {', '.join(names)} en {svc.description or svc.service}")
    if data.vehicle_type not in ("auto", "camioneta"):
        raise HTTPException(status_code=400, detail="Indica si el vehículo es auto o camioneta")
    if data.over_existing_film is None:
        raise HTTPException(status_code=400, detail="Indica si el material va encima de un vidrio con material o de otro color")
    film_note = (data.over_existing_film_note or "").strip()
    if data.over_existing_film and len(film_note) < 3:
        raise HTTPException(status_code=400, detail="Describe en qué vidrios va encima y qué material o color tienen")
    items_disc = _apply_item_discounts(data.services)
    
    # ===== Código de descuento en check-in =====
    # Si la orden ya tiene un código aplicado (desde agendamiento), no se puede aplicar otro.
    final_value_raw = float(data.final_value or 0)
    disc_doc_ci = None
    disc_amount_ci = 0.0
    existing_disc = order.get("discount_code")
    if data.discount_code:
        if existing_disc:
            raise HTTPException(
                status_code=400,
                detail=f"Esta orden ya tiene aplicado el código {existing_disc}. No se puede aplicar otro código.",
            )
        disc_doc_ci = await _resolve_discount_code(data.discount_code)
        if not disc_doc_ci:
            raise HTTPException(status_code=400, detail="Código de descuento inválido, inactivo, vencido o agotado")
        disc_amount_ci = _compute_discount_amount(
            final_value_raw, disc_doc_ci.get("discount_type"), disc_doc_ci.get("discount_value")
        )
    elif existing_disc:
        # Reaplicar el descuento existente del agendamiento sobre el final_value bruto nuevo
        disc_amount_ci = _compute_discount_amount(
            final_value_raw, order.get("discount_type"), order.get("discount_value")
        )
    
    # final_value neto: descuento sobre la base sin IVA y luego IVA 19% (igual que el check-in y el PDF)
    disc_src = disc_doc_ci or (order if existing_disc else {})
    raw_base = _round_peso(final_value_raw / (1 + IVA_RATE)) if data.requires_invoice else final_value_raw
    price = _price_with_discount_and_iva(raw_base, disc_src.get("discount_type"), disc_src.get("discount_value"),
                                         bool(data.requires_invoice), items_disc)
    disc_amount_ci = price["discount"]
    has_discount = bool(disc_doc_ci or existing_disc or items_disc)
    net_final_value = round(price["total"], 2) if has_discount else final_value_raw
    
    update_data = {
        "services": [s.model_dump() for s in data.services],
        "final_value": net_final_value,
        "final_value_before_discount": final_value_raw if has_discount else order.get("final_value_before_discount"),
        "items_discount_amount": items_disc or None,
        "vehicle_type": data.vehicle_type,
        "over_existing_film": bool(data.over_existing_film),
        "over_existing_film_note": film_note if data.over_existing_film else None,
        "tax_base": price["tax_base"],
        "iva_amount": price["iva"],
        "signature_url": data.signature_url,
        "client_cedula": data.cedula_number,
        "risk_agreement_accepted": data.risk_agreement_accepted,
        "profile_photo_url": data.profile_photo_url,
        "payment_method": data.payment_method,
        "requires_invoice": bool(data.requires_invoice),
        "status": OrderStatus.INGRESADO.value,
        "ingreso_at": datetime.now(timezone.utc).isoformat(),
        # Asesor que realizó el check-in
        "checkin_by_id": current_user["id"],
        "checkin_by_name": current_user["name"],
        "updated_at": datetime.now(timezone.utc).isoformat()
    }

    # Orden firmada (PDF): queda archivada con las fotos y el video de la orden
    signed_pdf_bytes = _decode_signed_order_pdf(data.order_pdf)
    if signed_pdf_bytes:
        await db.order_documents.update_one(
            {"order_id": data.order_id, "kind": "orden_firmada"},
            {"$set": {
                "order_id": data.order_id, "kind": "orden_firmada",
                "data": BsonBinary(signed_pdf_bytes), "content_type": "application/pdf",
                "size": len(signed_pdf_bytes), "uploaded_by": current_user["id"],
                "created_at": datetime.now(timezone.utc).isoformat(),
            }},
            upsert=True,
        )
        update_data["signed_order_pdf_url"] = f"/orders/{data.order_id}/signed-order-pdf"

    if disc_doc_ci:
        update_data.update({
            "discount_code": disc_doc_ci.get("code"),
            "discount_amount": disc_amount_ci,
            "discount_type": disc_doc_ci.get("discount_type"),
            "discount_value": disc_doc_ci.get("discount_value"),
            "discount_applied_at": datetime.now(timezone.utc).isoformat(),
            "discount_applied_stage": "checkin",
        })
    elif existing_disc:
        # Actualizar monto del descuento ya existente para reflejar el nuevo final_value_before_discount
        update_data["discount_amount"] = disc_amount_ci
    
    await db.orders.update_one({"id": data.order_id}, {"$set": update_data})
    
    # Incrementar uso del código si se aplicó en check-in
    if disc_doc_ci:
        try:
            await db.discount_codes.update_one(
                {"code": disc_doc_ci["code"]},
                {"$inc": {"usage_count": 1}, "$set": {"last_used_at": datetime.now(timezone.utc).isoformat()}}
            )
        except Exception as _e:
            logger.warning(f"[discount] no se pudo incrementar uso de {disc_doc_ci.get('code')}: {_e}")
    
    # Log history
    await log_order_history(
        data.order_id, "INGRESO_APROBADO", 
        OrderStatus.AGENDADO.value, OrderStatus.INGRESADO.value,
        current_user["id"], current_user["name"],
        {"final_value": data.final_value, "services_count": len(data.services)}
    )
    
    # Si lleva accesorios, crear la solicitud de despacho para el usuario de accesorios
    try:
        order_ci = await db.orders.find_one({"id": data.order_id}, {"_id": 0})
        await _sync_accessory_request(order_ci, current_user)
    except Exception as e:
        logger.error(f"[accesorios] solicitud al aprobar ingreso {data.order_id}: {e}")

    # Fotos y Revisión 360° que Calidad ya registró hoy para esta placa
    try:
        await _link_records_to_order(data.order_id, current_user)
    except Exception as e:
        logger.error(f"[calidad] vincular registros al ingreso {data.order_id}: {e}")

    if data.over_existing_film:
        film_msg = (f"{order['plate']} · {'Camioneta' if data.vehicle_type == 'camioneta' else 'Auto'}: el material va ENCIMA "
                    f"de un vidrio con material o de otro color. {film_note}")
        for role in ("corte", "coordinador"):
            await create_alert(role, AlertType.MATERIAL_ENCIMA, "⚠ Material encima de otro", film_msg, data.order_id)

    # Alert coordinators
    await create_alert(
        "coordinador", AlertType.NUEVO_INGRESO,
        "Nuevo vehículo ingresado",
        f"Vehículo {order['plate']} - {order['client_name']} listo para asignación",
        data.order_id
    )
    
    # Enviar recibo de ingreso por email (PDF firmado + foto frontal) si hay correo
    email_sent = False
    if order.get("client_email"):
        try:
            order_after = await db.orders.find_one({"id": data.order_id}, {"_id": 0})
            pdf_bytes = build_ingreso_receipt(order_after)
            attachments = [_pdf_attachment(f"recibo_ingreso_{order.get('order_code')}.pdf", pdf_bytes)]
            if signed_pdf_bytes:
                attachments.insert(0, _pdf_attachment(f"orden_firmada_{order.get('order_code')}.pdf", signed_pdf_bytes))
            attachments.extend(brand_attachments())
            front = order_after.get("profile_photo_url")
            front_att = _photo_attachment("foto_frontal.jpg", front) if front else None
            if front_att:
                attachments.append(front_att)
            photo_count = 1 if front_att else 0
            html = build_ingreso_html(order_after, pdf_attached=True, photo_count=photo_count,
                                      signed_order_attached=bool(signed_pdf_bytes))
            eid = await _send_email_with_attachments(
                order["client_email"],
                f"¡Recibo de ingreso! #{order.get('order_code')} · PolarizadosYA!",
                html, attachments,
            )
            email_sent = bool(eid)
        except Exception as e:
            logger.error(f"[ingreso-email] {e}")

    return {"message": "Ingreso aprobado exitosamente", "email_sent": email_sent}

MAX_SIGNED_ORDER_PDF_BYTES = 5 * 1024 * 1024

def _decode_signed_order_pdf(data_uri: Optional[str]) -> Optional[bytes]:
    """Decodifica el PDF firmado (data URI o base64). Devuelve None si no es un PDF válido."""
    if not data_uri:
        return None
    try:
        b64 = data_uri.split(",", 1)[1] if data_uri.startswith("data:") else data_uri
        raw = base64.b64decode(b64)
    except Exception:
        return None
    if not raw.startswith(b"%PDF") or len(raw) > MAX_SIGNED_ORDER_PDF_BYTES:
        return None
    return raw


@api_router.get("/orders/{order_id}/signed-order-pdf")
async def get_signed_order_pdf(order_id: str, current_user: dict = Depends(get_current_user)):
    """Descarga la orden firmada por el cliente en el check-in."""
    doc = await db.order_documents.find_one({"order_id": order_id, "kind": "orden_firmada"}, {"_id": 0})
    if not doc:
        raise HTTPException(status_code=404, detail="Esta orden no tiene PDF firmado")
    return FastAPIResponse(content=bytes(doc["data"]), media_type="application/pdf")


# Step 3: Inspection 360
@api_router.post("/orders/inspection")
async def save_inspection(data: InspectionData, current_user: dict = Depends(require_roles([UserRole.ADMIN, UserRole.ASESOR, UserRole.COORDINADOR, UserRole.CALIDAD]))):
    """Step 3: Save inspection data - Status: EN_REVISION"""
    order = await db.orders.find_one({"id": data.order_id}, {"_id": 0})
    if not order:
        raise HTTPException(status_code=404, detail="Orden no encontrada")
    if order["status"] != OrderStatus.INGRESADO.value:
        raise HTTPException(status_code=400, detail="La orden debe estar en estado INGRESADO")
    
    update_data = {
        # Conserva las fotos que Calidad ya había registrado para este vehículo
        "inspection_photos": (order.get("inspection_photos") or []) + list(data.photos or []),
        "inspection_video_url": data.video_url,
        "inspection_notes": data.notes,
        "status": OrderStatus.EN_REVISION.value,
        "inspection_at": datetime.now(timezone.utc).isoformat(),
        "updated_at": datetime.now(timezone.utc).isoformat()
    }
    # Si no hay profile_photo_url y se subieron fotos, usar la primera como foto de perfil
    if not order.get("profile_photo_url") and data.photos:
        update_data["profile_photo_url"] = data.photos[0]
    
    await db.orders.update_one({"id": data.order_id}, {"$set": update_data})
    
    # Log history
    await log_order_history(
        data.order_id, "INSPECCION_COMPLETADA",
        OrderStatus.INGRESADO.value, OrderStatus.EN_REVISION.value,
        current_user["id"], current_user["name"],
        {"photos_count": len(data.photos), "has_video": bool(data.video_url)}
    )
    
    # Alert coordinators for assignment
    await create_alert(
        "coordinador", AlertType.NUEVO_INGRESO,
        "Vehículo listo para asignación",
        f"Inspección 360° completada para {order['plate']}",
        data.order_id
    )
    
    return {"message": "Inspección guardada exitosamente"}

# Video de la Revisión 360° — se guarda en su propia colección para no inflar
# el documento de la orden (GET /orders devuelve órdenes completas).
MAX_INSPECTION_VIDEO_BYTES = 15 * 1024 * 1024

@api_router.post("/orders/{order_id}/inspection-video")
async def upload_inspection_video(
    order_id: str,
    file: UploadFile = File(...),
    current_user: dict = Depends(require_roles([UserRole.ADMIN, UserRole.ASESOR, UserRole.COORDINADOR, UserRole.CALIDAD])),
):
    order = await db.orders.find_one({"id": order_id}, {"_id": 0, "id": 1})
    if not order:
        raise HTTPException(status_code=404, detail="Orden no encontrada")
    data = await file.read()
    if not data:
        raise HTTPException(status_code=400, detail="El video está vacío")
    if len(data) > MAX_INSPECTION_VIDEO_BYTES:
        raise HTTPException(status_code=413, detail="El video supera el tamaño máximo (15 MB)")

    now = datetime.now(timezone.utc).isoformat()
    await db.inspection_videos.update_one(
        {"order_id": order_id},
        {"$set": {
            "order_id": order_id,
            "data": BsonBinary(data),
            "content_type": file.content_type or "video/webm",
            "size": len(data),
            "uploaded_by": current_user["id"],
            "created_at": now,
        }},
        upsert=True,
    )
    video_url = f"/orders/{order_id}/inspection-video"
    await db.orders.update_one({"id": order_id}, {"$set": {"inspection_video_url": video_url, "updated_at": now}})
    return {"video_url": video_url, "size": len(data)}

@api_router.get("/orders/{order_id}/inspection-video")
async def get_inspection_video(order_id: str, current_user: dict = Depends(get_current_user)):
    doc = await db.inspection_videos.find_one({"order_id": order_id})
    if not doc:
        raise HTTPException(status_code=404, detail="Esta orden no tiene video de revisión")
    return FastAPIResponse(content=bytes(doc["data"]), media_type=doc.get("content_type") or "video/webm")

@api_router.get("/inspected-vehicles")
async def get_inspected_vehicles(
    current_user: dict = Depends(require_roles([UserRole.ADMIN, UserRole.ASESOR, UserRole.COORDINADOR])),
):
    """Vehículos con Revisión 360° completada (sin las fotos, solo el conteo)."""
    pipeline = [
        {"$match": {"inspection_at": {"$ne": None}}},
        {"$project": {
            "_id": 0, "id": 1, "order_code": 1, "plate": 1, "brand": 1, "model": 1, "year": 1,
            "color": 1, "client_name": 1, "client_phone": 1, "status": 1, "is_postventa": 1,
            "checkin_by_name": 1, "signed_order_pdf_url": 1,
            "ingreso_at": 1, "inspection_at": 1, "inspection_notes": 1, "inspection_video_url": 1,
            "photos_count": {"$size": {"$ifNull": ["$inspection_photos", []]}},
        }},
        {"$sort": {"inspection_at": -1}},
        {"$limit": 500},
    ]
    return await db.orders.aggregate(pipeline, allowDiskUse=True).to_list(500)

# ============================================================
# Pre-Asignación de Técnico (Autos por Asignar) — antes de Corte
# ============================================================

class PreAssignTechnician(BaseModel):
    order_id: str
    technician_id: str
    service_time_minutes: int

@api_router.get("/tech-queue/pending")
async def get_pending_tech_assignment(current_user: dict = Depends(require_roles([UserRole.ADMIN, UserRole.COORDINADOR]))):
    """Listado de autos en cola para pre-asignar técnico (en_revision sin técnico)."""
    cursor = db.orders.find(
        {
            "status": {"$in": ["en_revision", "en_corte"]},
            "$or": [
                {"pre_assigned_technician_id": {"$exists": False}},
                {"pre_assigned_technician_id": None},
            ],
            "assigned_technician_id": {"$in": [None]},
        },
        {"_id": 0}
    ).sort("ingreso_at", 1)
    return [OrderResponse(**o) async for o in cursor]

@api_router.get("/tech-queue/by-technician")
async def get_orders_by_technician(current_user: dict = Depends(require_roles([UserRole.ADMIN, UserRole.COORDINADOR]))):
    """Autos ya pre-asignados a cada técnico (en_revision/en_corte, aún sin pasar a asignado)."""
    cursor = db.orders.find(
        {
            "status": {"$in": ["en_revision", "en_corte"]},
            "pre_assigned_technician_id": {"$ne": None},
            "assigned_technician_id": {"$in": [None]},
        },
        {"_id": 0}
    )
    return [OrderResponse(**o) async for o in cursor]

@api_router.post("/tech-queue/pre-assign")
async def pre_assign_technician(data: PreAssignTechnician, current_user: dict = Depends(require_roles([UserRole.ADMIN, UserRole.COORDINADOR]))):
    """Pre-asignar técnico a una orden ANTES del corte. No cambia status."""
    order = await db.orders.find_one({"id": data.order_id}, {"_id": 0})
    if not order:
        raise HTTPException(status_code=404, detail="Orden no encontrada")
    if order["status"] not in ("en_revision", "en_corte"):
        raise HTTPException(
            status_code=400,
            detail=f"La orden debe estar en Revisión 360° o En Corte. Estado actual: {order['status']}"
        )
    technician = await db.users.find_one({"id": data.technician_id, "role": "tecnico"}, {"_id": 0})
    if not technician:
        raise HTTPException(status_code=404, detail="Técnico no encontrado")

    await db.orders.update_one(
        {"id": data.order_id},
        {"$set": {
            "pre_assigned_technician_id": data.technician_id,
            "pre_assigned_technician_name": technician["name"],
            "service_time_minutes": data.service_time_minutes,
            "pre_assigned_at": datetime.now(timezone.utc).isoformat(),
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }}
    )
    await log_order_history(
        data.order_id, "TECNICO_PRE_ASIGNADO",
        order["status"], order["status"],
        current_user["id"], current_user["name"],
        {"technician_name": technician["name"], "service_time_minutes": data.service_time_minutes}
    )
    return {"message": "Técnico pre-asignado correctamente"}

@api_router.post("/orders/{order_id}/clear-pre-assignment")
async def clear_pre_assignment(order_id: str, current_user: dict = Depends(require_roles([UserRole.ADMIN, UserRole.COORDINADOR]))):
    """Limpiar pre-asignación (mover orden de vuelta a la cola)."""
    order = await db.orders.find_one({"id": order_id}, {"_id": 0})
    if not order:
        raise HTTPException(status_code=404, detail="Orden no encontrada")
    await db.orders.update_one(
        {"id": order_id},
        {"$set": {
            "pre_assigned_technician_id": None,
            "pre_assigned_technician_name": None,
            "pre_assigned_at": None,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }}
    )
    return {"message": "Pre-asignación removida"}

# Step 4: Assignment (Coordinator)
# Flujo: Revisión 360° → asignar 2 técnicos → Corte (si lleva Polarizado/PPF/Ultrasecure) → Instalación.
CUTTING_KEYWORDS = ["polarizado", "ppf", "ultrasecure", "nanooptik", "huperoptik", "black_ceramic",
                    "ultraoptik", "ceramic_i3", "mixto", "micras", "sunroof", "matte", "brillante", "wrap"]


def _order_needs_cutting(order: dict) -> bool:
    """La orden pasa por Corte si tiene algún servicio de Polarizado, PPF o Ultrasecure."""
    for svc in (order.get("services") or []):
        if not isinstance(svc, dict):
            continue
        svc_id = (svc.get("service") or "").lower().replace(" ", "_")
        svc_desc = (svc.get("description") or "").lower()
        if any(kw in svc_id or kw in svc_desc for kw in CUTTING_KEYWORDS):
            return True
    return False


async def _assign_technicians(order: dict, technician_ids: List[str], minutes: Optional[int], current_user: dict,
                              assignments: Optional[List[TechnicianAssignment]] = None) -> dict:
    services_by_id: Dict[str, List[str]] = {}
    if assignments:
        for a in assignments:
            tid = (a.technician_id or "").strip()
            if not tid:
                continue
            if tid in services_by_id:
                raise HTTPException(status_code=400, detail="Un técnico está repetido en la asignación")
            areas = [x for x in dict.fromkeys(a.services or []) if x]
            bad = [x for x in areas if x not in TECH_SERVICE_AREAS]
            if bad:
                raise HTTPException(status_code=400, detail=f"Servicio no válido: {', '.join(bad)}")
            if not areas:
                raise HTTPException(status_code=400, detail="Elige el servicio de cada técnico (Polarizado, PPF, Ultrasecure, Accesorios o Detailing)")
            services_by_id[tid] = areas
        ids = list(services_by_id)
    else:
        ids = [t for t in dict.fromkeys(i.strip() for i in technician_ids if i and i.strip())]
    if not 1 <= len(ids) <= MAX_TECHNICIANS:
        raise HTTPException(status_code=400, detail=f"Asigna entre 1 y {MAX_TECHNICIANS} técnicos")
    status = order["status"]
    if status == OrderStatus.INGRESADO.value:
        raise HTTPException(status_code=400, detail="Primero completa la Revisión 360° del vehículo")
    if status not in (OrderStatus.EN_REVISION.value, OrderStatus.EN_CORTE.value, OrderStatus.ASIGNADO.value):
        raise HTTPException(status_code=400, detail=f"No se pueden cambiar los técnicos en estado {status}")
    techs = []
    for tid in ids:
        tech = await db.users.find_one({"id": tid, "role": UserRole.TECNICO.value}, {"_id": 0})
        if not tech:
            raise HTTPException(status_code=404, detail="Técnico no encontrado")
        techs.append(tech)

    needs_cutting = _order_needs_cutting(order)
    new_status = status
    if status == OrderStatus.EN_REVISION.value:
        new_status = OrderStatus.EN_CORTE.value if needs_cutting else OrderStatus.ASIGNADO.value
    now = datetime.now(timezone.utc).isoformat()
    second = techs[1] if len(techs) > 1 else None
    update = {
        "assigned_technicians": [{"id": t["id"], "name": t["name"], "services": services_by_id.get(t["id"], [])} for t in techs],
        # Principal y apoyo se mantienen para las pantallas y reportes anteriores
        "assigned_technician_id": techs[0]["id"],
        "assigned_technician_name": techs[0]["name"],
        "assigned_technician_2_id": second["id"] if second else None,
        "assigned_technician_2_name": second["name"] if second else None,
        # Corte de Piezas muestra el técnico pre-asignado
        "pre_assigned_technician_id": techs[0]["id"],
        "pre_assigned_technician_name": techs[0]["name"],
        "service_time_minutes": minutes or order.get("service_time_minutes") or 60,
        "assigned_at": order.get("assigned_at") or now,
        "status": new_status,
        "updated_at": now,
    }
    if new_status == OrderStatus.EN_CORTE.value and not order.get("cutting_status"):
        update["cutting_status"] = "pendiente"
    await db.orders.update_one({"id": order["id"]}, {"$set": update})

    names = ", ".join(t["name"] for t in techs)
    await log_order_history(
        order["id"], "TECNICOS_ASIGNADOS", status, new_status,
        current_user["id"], current_user["name"],
        {"technicians": [t["name"] + (f" ({', '.join(TECH_SERVICE_AREAS[x] for x in services_by_id.get(t['id'], []))})"
                                      if services_by_id.get(t["id"]) else "") for t in techs],
         "next_step": "corte" if new_status == OrderStatus.EN_CORTE.value else "instalacion"},
    )
    if status == OrderStatus.EN_REVISION.value and new_status == OrderStatus.EN_CORTE.value:
        await create_alert(
            UserRole.CORTE.value, AlertType.NUEVO_CORTE,
            "Nuevo vehículo para corte",
            f"{order.get('plate')} · técnicos: {names}",
            order["id"],
        )
    step = "Pasa a Corte; te avisaremos cuando esté listo para instalar" if new_status == OrderStatus.EN_CORTE.value \
        else "Listo para instalación"
    for t in techs:
        mine = ", ".join(TECH_SERVICE_AREAS[x] for x in services_by_id.get(t["id"], []))
        await db.alerts.insert_one({
            "id": str(uuid.uuid4()),
            "recipient_id": t["id"],
            "alert_type": AlertType.SERVICIO_ASIGNADO.value,
            "title": ("⚠ " if order.get("over_existing_film") else "") + "Nuevo servicio asignado" + (f" · {mine}" if mine else ""),
            "message": f"Vehículo {order.get('plate')}"
                       + (f" ({'camioneta' if order.get('vehicle_type') == 'camioneta' else 'auto'})" if order.get("vehicle_type") else "")
                       + f" con {names}. {step}."
                       + (f" ATENCIÓN: el material va encima de un vidrio con material o de otro color. {order.get('over_existing_film_note') or ''}"
                          if order.get("over_existing_film") else ""),
            "order_id": order["id"],
            "read": False,
            "created_at": now,
        })
    return {"message": "Técnicos asignados", "status": new_status, "needs_cutting": needs_cutting}


@api_router.post("/orders/{order_id}/assign-technicians")
async def assign_technicians(order_id: str, data: AssignTechnicians, current_user: dict = Depends(require_roles([UserRole.ADMIN, UserRole.COORDINADOR]))):
    """Asigna técnico principal y de apoyo. Si la orden lleva Polarizado/PPF/Ultrasecure pasa a Corte;
    si no, queda lista para instalación."""
    order = await db.orders.find_one({"id": order_id}, {"_id": 0})
    if not order:
        raise HTTPException(status_code=404, detail="Orden no encontrada")
    return await _assign_technicians(order, data.technician_ids, data.service_time_minutes, current_user, data.assignments)


@api_router.post("/orders/assign")
async def assign_technician(data: AssignTechnician, current_user: dict = Depends(require_roles([UserRole.ADMIN, UserRole.COORDINADOR]))):
    """Compatibilidad: asignar un solo técnico (mismo flujo que assign-technicians)."""
    order = await db.orders.find_one({"id": data.order_id}, {"_id": 0})
    if not order:
        raise HTTPException(status_code=404, detail="Orden no encontrada")
    return await _assign_technicians(order, [data.technician_id], data.service_time_minutes, current_user)

# Step 5: Start service (Technician)
@api_router.post("/orders/{order_id}/start-service")
async def start_service(order_id: str, current_user: dict = Depends(require_roles([UserRole.ADMIN, UserRole.TECNICO]))):
    """Technician starts working - Status: EN_PROCESO"""
    order = await db.orders.find_one({"id": order_id}, {"_id": 0})
    if not order:
        raise HTTPException(status_code=404, detail="Orden no encontrada")
    if order["status"] != OrderStatus.ASIGNADO.value:
        raise HTTPException(status_code=400, detail="La orden debe estar lista para instalación")
    if current_user["role"] == UserRole.TECNICO.value and current_user["id"] not in _order_tech_ids(order):
        raise HTTPException(status_code=403, detail="Este servicio no está asignado a ti")
    
    update_data = {
        "status": OrderStatus.EN_PROCESO.value,
        "service_started_at": datetime.now(timezone.utc).isoformat(),
        "updated_at": datetime.now(timezone.utc).isoformat()
    }
    
    await db.orders.update_one({"id": order_id}, {"$set": update_data})
    
    # Log history
    await log_order_history(
        order_id, "SERVICIO_INICIADO",
        OrderStatus.ASIGNADO.value, OrderStatus.EN_PROCESO.value,
        current_user["id"], current_user["name"],
        {}
    )
    
    return {"message": "Servicio iniciado"}

# Step 5b: Complete service (Technician)
@api_router.post("/orders/complete-service")
async def complete_service(data: TechnicianReport, current_user: dict = Depends(require_roles([UserRole.ADMIN, UserRole.TECNICO]))):
    """Technician completes service - Status: SERVICIO_COMPLETADO"""
    order = await db.orders.find_one({"id": data.order_id}, {"_id": 0})
    if not order:
        raise HTTPException(status_code=404, detail="Orden no encontrada")
    if order["status"] != OrderStatus.EN_PROCESO.value:
        raise HTTPException(status_code=400, detail="La orden debe estar en estado EN_PROCESO")
    
    if current_user["role"] == UserRole.TECNICO.value and current_user["id"] not in _order_tech_ids(order):
        raise HTTPException(status_code=403, detail="Este servicio no está asignado a ti")
    
    is_postventa = bool(order.get("is_postventa"))
    new_status = OrderStatus.ENTREGADO.value if is_postventa else OrderStatus.EN_CALIDAD.value
    
    photos = [p for p in (data.completion_photos or []) if p][:10]
    if len(photos) < MIN_COMPLETION_PHOTOS:
        raise HTTPException(status_code=400, detail=f"Adjunta mínimo {MIN_COMPLETION_PHOTOS} fotos del servicio terminado")
    services = order.get("services") or []
    picked = sorted({i for i in (data.installed_services or []) if isinstance(i, int) and 0 <= i < len(services)})
    if services and not picked:
        raise HTTPException(status_code=400, detail="Marca qué servicios instalaste")
    installed = [{"index": i, "name": _service_label(services[i])} for i in picked]
    now = datetime.now(timezone.utc).isoformat()
    
    update_data = {
        **({} if is_postventa else _quality_entry_fields(now)),
        "installed_services": installed,
        "installed_by_id": current_user["id"],
        "installed_by_name": current_user["name"],
        "status": new_status,
        "service_completed_at": now,
        "technician_notes": data.notes,
        "service_completion_notes": data.notes,
        "service_completion_photos": photos,
        "updated_at": datetime.now(timezone.utc).isoformat()
    }
    if is_postventa:
        update_data["delivered_at"] = datetime.now(timezone.utc).isoformat()
        update_data["ready_for_delivery"] = True
    
    await db.orders.update_one({"id": data.order_id}, {"$set": update_data})
    
    # Auto-release bahía assigned to this order (technician completes → bahia is freed automatically)
    bahia_id = order.get("bahia_id")
    if bahia_id:
        await db.bahias.update_one(
            {"id": bahia_id},
            {"$set": {"current_order_id": None, "assigned_at": None}}
        )
    
    # Log history
    await log_order_history(
        data.order_id, "SERVICIO_COMPLETADO_POSTVENTA" if is_postventa else "SERVICIO_COMPLETADO_TECNICO",
        OrderStatus.EN_PROCESO.value, new_status,
        current_user["id"], current_user["name"],
        {"technician_notes": data.notes, "is_postventa": is_postventa, "photos_count": len(photos), "bahia_released": bahia_id,
         "installed_services": [x["name"] for x in installed]}
    )
    
    if not is_postventa:
        # Pasa a control de calidad (solo órdenes normales)
        await _notify_quality(order)
        return {"message": "Instalación completada, enviada a control de calidad"}
    return {"message": "Postventa/Garantía completada y cerrada"}

# Step 6: Payment (Facturacion)
@api_router.post("/orders/payment")
async def process_payment(data: PaymentApproval, current_user: dict = Depends(require_roles([UserRole.ADMIN, UserRole.FACTURACION]))):
    """Process payment (legalizar) - Status: TERMINADO_PAGADO or TERMINADO_FALTA_PAGO.
    
    Once paid, sets ready_for_delivery=True so vehicle is queued for handover.
    """
    order = await db.orders.find_one({"id": data.order_id}, {"_id": 0})
    if not order:
        raise HTTPException(status_code=404, detail="Orden no encontrada")
    if order["status"] not in (OrderStatus.SERVICIO_COMPLETADO.value, OrderStatus.TERMINADO_FALTA_PAGO.value):
        raise HTTPException(
            status_code=400,
            detail=f"La orden debe estar en SERVICIO_COMPLETADO o TERMINADO_FALTA_PAGO. Estado actual: {order['status']}"
        )
    
    new_status = OrderStatus.TERMINADO_PAGADO.value if data.payment_method else OrderStatus.TERMINADO_FALTA_PAGO.value
    
    update_data = {
        "status": new_status,
        "payment_method": data.payment_method,
        "payment_reference": data.payment_reference,
        "discount_code": data.discount_code,
        "discount_amount": data.discount_amount,
        "paid_at": datetime.now(timezone.utc).isoformat() if data.payment_method else None,
        "ready_for_delivery": new_status == OrderStatus.TERMINADO_PAGADO.value,
        "updated_at": datetime.now(timezone.utc).isoformat()
    }
    
    await db.orders.update_one({"id": data.order_id}, {"$set": update_data})
    
    # Log history
    await log_order_history(
        data.order_id, "PAGO_LEGALIZADO" if data.payment_method else "PAGO_PENDIENTE",
        order["status"], new_status,
        current_user["id"], current_user["name"],
        {"payment_method": data.payment_method, "payment_reference": data.payment_reference, "discount_amount": data.discount_amount}
    )
    
    return {
        "message": "Pago legalizado - Listo para entrega" if data.payment_method else "Marcado como pendiente de pago",
        "new_status": new_status,
        "ready_for_delivery": new_status == OrderStatus.TERMINADO_PAGADO.value,
    }


@api_router.get("/billing/pending")
async def list_pending_billing(current_user: dict = Depends(require_roles([UserRole.ADMIN, UserRole.FACTURACION, UserRole.COORDINADOR]))):
    """Listar todas las órdenes encoladas para pago/legalización (servicio_completado o terminado_falta_pago)."""
    orders = await db.orders.find(
        {"status": {"$in": [OrderStatus.SERVICIO_COMPLETADO.value, OrderStatus.TERMINADO_FALTA_PAGO.value]}},
        {"_id": 0}
    ).sort("service_completed_at", -1).to_list(200)
    return orders

# Step 7: Delivery
@api_router.post("/orders/delivery")
async def confirm_delivery(data: DeliveryConfirmation, current_user: dict = Depends(require_roles([UserRole.ADMIN, UserRole.FACTURACION]))):
    """Confirm delivery with photo - Status: ENTREGADO"""
    order = await db.orders.find_one({"id": data.order_id}, {"_id": 0})
    if not order:
        raise HTTPException(status_code=404, detail="Orden no encontrada")
    if order["status"] not in [OrderStatus.TERMINADO_PAGADO.value, OrderStatus.TERMINADO_FALTA_PAGO.value]:
        raise HTTPException(status_code=400, detail="La orden debe estar en estado de facturación")
    if order.get("quality_required") and not order.get("exit_certificate"):
        raise HTTPException(status_code=400, detail="Genera el certificado de salida antes de entregar el vehículo")
    
    # Validate delivery photo
    if not data.delivery_photo_url:
        raise HTTPException(status_code=400, detail="La foto de entrega es obligatoria")
    
    update_data = {
        "status": OrderStatus.ENTREGADO.value,
        "delivery_photo_url": data.delivery_photo_url,
        "delivered_at": datetime.now(timezone.utc).isoformat(),
        "updated_at": datetime.now(timezone.utc).isoformat()
    }
    
    await db.orders.update_one({"id": data.order_id}, {"$set": update_data})
    
    # Log history
    await log_order_history(
        data.order_id, "VEHICULO_ENTREGADO",
        order["status"], OrderStatus.ENTREGADO.value,
        current_user["id"], current_user["name"],
        {}
    )
    
    return {"message": "Entrega confirmada exitosamente"}

# Desistimiento (Coordinator)
@api_router.post("/orders/{order_id}/desistimiento")
async def process_desistimiento(order_id: str, current_user: dict = Depends(require_roles([UserRole.ADMIN, UserRole.COORDINADOR]))):
    """Client withdraws - Status: DESISTIMIENTO"""
    order = await db.orders.find_one({"id": order_id}, {"_id": 0})
    if not order:
        raise HTTPException(status_code=404, detail="Orden no encontrada")
    if order["status"] in [OrderStatus.ENTREGADO.value, OrderStatus.DESISTIMIENTO.value]:
        raise HTTPException(status_code=400, detail="No se puede procesar desistimiento en este estado")
    
    old_status = order["status"]
    update_data = {
        "status": OrderStatus.DESISTIMIENTO.value,
        "updated_at": datetime.now(timezone.utc).isoformat()
    }
    
    await db.orders.update_one({"id": order_id}, {"$set": update_data})
    
    # Log history
    await log_order_history(
        order_id, "DESISTIMIENTO",
        old_status, OrderStatus.DESISTIMIENTO.value,
        current_user["id"], current_user["name"],
        {"reason": "Cliente desistió del servicio"}
    )
    
    # Alert all relevant roles
    await create_alert("facturacion", AlertType.DESISTIMIENTO, "Desistimiento de servicio", f"Cliente {order['client_name']} desistió del servicio", order_id)
    
    return {"message": "Desistimiento procesado"}

# ==================== ALERTS ENDPOINTS ====================
@api_router.get("/alerts", response_model=List[AlertResponse])
async def get_alerts(category: Optional[str] = None, current_user: dict = Depends(get_current_user)):
    query = {"recipient_id": current_user["id"]}
    if category:
        query["category"] = category
    alerts = await db.alerts.find(query, {"_id": 0}).sort("created_at", -1).to_list(100 if not category else 200)
    return [AlertResponse(**a) for a in alerts]

@api_router.put("/alerts/read-all")
async def mark_all_alerts_read(category: Optional[str] = None, current_user: dict = Depends(get_current_user)):
    query = {"recipient_id": current_user["id"], "read": False}
    if category:
        query["category"] = category
    res = await db.alerts.update_many(query, {"$set": {"read": True}})
    return {"message": "Alertas marcadas como leídas", "count": res.modified_count}

@api_router.put("/alerts/{alert_id}/read")
async def mark_alert_read(alert_id: str, current_user: dict = Depends(get_current_user)):
    result = await db.alerts.update_one({"id": alert_id, "recipient_id": current_user["id"]}, {"$set": {"read": True}})
    if result.modified_count == 0:
        raise HTTPException(status_code=404, detail="Alerta no encontrada")
    return {"message": "Alerta marcada como leída"}

@api_router.get("/alerts/unread-count")
async def get_unread_alert_count(current_user: dict = Depends(get_current_user)):
    count = await db.alerts.count_documents({"recipient_id": current_user["id"], "read": False})
    return {"count": count}

# ==================== DASHBOARD ENDPOINTS ====================
@api_router.get("/dashboard/stats")
async def get_dashboard_stats(current_user: dict = Depends(get_current_user)):
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    
    stats = {
        "agendados": await db.orders.count_documents({"status": "agendado"}),
        "ingresados": await db.orders.count_documents({"status": "ingresado"}),
        "en_revision": await db.orders.count_documents({"status": "en_revision"}),
        "asignados": await db.orders.count_documents({"status": "asignado"}),
        "en_proceso": await db.orders.count_documents({"status": "en_proceso"}),
        "en_calidad": await db.orders.count_documents({"status": "en_calidad"}),
        "servicio_completado": await db.orders.count_documents({"status": "servicio_completado"}),
        "terminado_falta_pago": await db.orders.count_documents({"status": "terminado_falta_pago"}),
        "terminado_pagado": await db.orders.count_documents({"status": "terminado_pagado"}),
        "entregados_hoy": await db.orders.count_documents({"status": "entregado", "delivered_at": {"$regex": f"^{today}"}}),
        "citas_hoy": await db.orders.count_documents({"date": today}),
    }
    
    return stats

# ==================== SERVICES CATALOG ====================
# Catálogo completo de servicios organizados por categorías
# Películas de polarizado que acompañan al Ultrasecure (definen su precio sugerido)
ULTRASECURE_FILMS = [
    {"id": "nano", "label": "Nano"},
    {"id": "black_ceramic", "label": "Black Ceramic"},
    {"id": "3m_ir", "label": "3M IR"},
    {"id": "ceramic_i3", "label": "Ceramic i3"},
    {"id": "ceramic_i3_plus", "label": "Ceramic i3+"},
    {"id": "huperoptik", "label": "Hüperoptik"},
]

def _acc_options(prefix: str, names: List[str]) -> List[Dict[str, str]]:
    def slug(t: str) -> str:
        t = t.lower().replace("ñ", "n")
        for a, b in (("á", "a"), ("é", "e"), ("í", "i"), ("ó", "o"), ("ú", "u")):
            t = t.replace(a, b)
        return re.sub(r"[^a-z0-9]+", "_", t).strip("_")
    return [{"id": f"acc_{prefix}_{slug(n)}", "name": n} for n in names]


ACCESSORY_GROUPS = [
    {"id": "tuercas", "name": "Tuercas", "type": "select", "options": _acc_options("tuercas", [
        "Tuercas MG 12 x 1.5 CC", "Tuercas MG 12 x 1.5 SC", "Tuercas MG 12 x 1.25 SC", "Tuercas MG 14 x 1.5 CC",
        "Tuercas MG 14 x 1.5 CS", "Tuercas IMAPAR 12 x 1.5 SC", "Tuercas IMAPAR 12 x 1.25 SC",
        "Tuercas IMAPAR 14 x 1.5 SC", "Tuercas MG 14 x 1.5 CS Tesla", "Tuerca FARAD 14 x 1.5 Tesla"])},
    {"id": "pernos", "name": "Pernos de seguridad", "type": "select", "options": _acc_options("pernos", [
        "Pernos de seguridad 12 x 1.5", "Pernos de seguridad 12 x 1.25", "Pernos de seguridad 14 x 1.5"])},
    {"id": "productos", "name": "Productos", "type": "multi", "options": _acc_options("productos", [
        "Guayas", "Cinta amarilla", "Cinta negra", "Colonbinas", "Tollas amarillas", "Silicona", "Sika",
        "Glass Cleaner"])},
    {"id": "plumillas", "name": "Plumillas Defender", "type": "select", "options": _acc_options("plumillas", [
        f"Plumillas Defender {n} pulgadas" for n in (12, 14, 16, 18, 20, 22, 24, 26, 28)])},
    {"id": "tapetes", "name": "Tapetes", "type": "select", "options": _acc_options("tapetes", [
        "Tapetes Prado LC250", "Tapetes Toyota Corolla Cross", "Tapetes baúl Toyota Corolla Cross", "Tapetes de KA",
        "Tapetes de Magdas 2", "Tapetes de Prado cara vieja", "Tapetes de Tesla Model 3",
        "Tapetes universales Defender", "Tapetes de Tesla Model Y"])},
    {"id": "tiro_arrastre", "name": "Tiro de arrastre", "type": "single", "options": _acc_options("tiro", [
        "Tiro de arrastre Toyota Corolla Cross", "Tiro de arrastre Toyota Prado Runner",
        "Tiro de arrastre Toyota Fortuner"])},
    {"id": "otros", "name": "Otros", "type": "single", "options": _acc_options("otros", [
        "Cadenas Defender", "Lengüetas", "Seguro de llanta Toyota", "Plato de Defender",
        "Seguro de llanta Toyota universal", "Seguro de llanta Toyota Prado", "Hidrofilms", "Opulum"])},
    {"id": "camaras", "name": "Cámaras", "type": "single", "options": _acc_options("camaras", [
        "Cámara 4K", "Cámara estándar"])},
    {"id": "guayas_camaras", "name": "Guayas cámaras", "type": "multi", "options": _acc_options("guayas_camaras", [
        "Guayas para cámaras"])},
    {"id": "seguros_luna", "name": "Seguros de luna", "type": "single", "options": _acc_options("seguros_luna", [
        "Seguros de luna"])},
]


SERVICES_CATALOG = {
    "polarizado": {
        "name": "Polarizado",
        "services": [
            {"id": "nanooptik", "name": "Nanooptik"},
            {"id": "black_ceramic_autobahn", "name": "Black Ceramic Autobahn"},
            {"id": "ultraoptik_aswf", "name": "Ultraoptik HÜPER OPTIK"},
            {"id": "ceramic_i3_autobahn", "name": "Ceramic i3 Autobahn"},
            {"id": "ceramic_i3_plus_autobahn", "name": "Ceramic i3+ Autobahn"},
            {"id": "huperoptik", "name": "Huperoptik"},
            {"id": "mixto", "name": "Mixto"},
        ]
    },
    # Ultrasecure (película de seguridad). protection_level: nivel de protección (%) para mostrar.
    "ultrasecure": {
        "name": "Ultrasecure",
        # El precio depende de la película de polarizado que se instala con el Ultrasecure
        # (incluye otros componentes y servicios). Es precio sugerido: se puede modificar.
        "films": ULTRASECURE_FILMS,
        "services": [
            {"id": "micras_300", "name": "300 Micras", "tagline": "Entrada",
             "description": "Protección básica del vidrio", "protection_level": 40,
             "resistencia": ["4 a 6 golpes contundentes", "2 a 3 impactos con arma traumática"],
             "entrega": "Entrega 1 día hábil",
             "film_prices": {"nano": 1200000, "black_ceramic": 1800000, "3m_ir": 2500000,
                             "ceramic_i3": 2800000, "ceramic_i3_plus": 3500000, "huperoptik": 3500000}},
            {"id": "micras_500", "name": "500 Micras", "tagline": "Alta resistencia",
             "description": "Mayor resistencia al impacto", "protection_level": 55,
             "resistencia": ["10 a 12 golpes contundentes", "4 a 6 impactos con arma traumática"],
             "entrega": "Entrega 1 día hábil",
             "film_prices": {"nano": 2000000, "black_ceramic": 2500000, "3m_ir": 3500000,
                             "ceramic_i3": 3800000, "ceramic_i3_plus": 4000000, "huperoptik": 4000000}},
            {"id": "micras_700", "name": "700 Micras", "tagline": "Protección reforzada",
             "protection_level": 70,
             "resistencia": ["14 a 16 golpes contundentes", "10 a 12 impactos con arma traumática"],
             "entrega": "Entrega 1 día hábil",
             "film_prices": {"nano": 3500000, "black_ceramic": 4000000, "3m_ir": 5000000,
                             "ceramic_i3": 5300000, "ceramic_i3_plus": 5500000, "huperoptik": 5500000}},
            {"id": "micras_1000", "name": "1.000 Micras", "tagline": "Protección superior",
             "description": "Refuerzo superior contra impactos", "protection_level": 85,
             "resistencia": ["20 a 22 golpes contundentes", "16 a 18 impactos con arma traumática"],
             "entrega": "Entrega de 1 a 2 días hábiles",
             "film_prices": {"nano": 5500000, "black_ceramic": 5800000, "3m_ir": 6000000,
                             "ceramic_i3": 6300000, "ceramic_i3_plus": 6500000, "huperoptik": 6500000}},
            {"id": "micras_1700", "name": "1.700 Micras", "tagline": "Máxima protección",
             "description": "Máximo nivel de protección disponible", "protection_level": 100,
             "resistencia": ["25 golpes contundentes", "45 a 50 impactos con arma traumática",
                             "1 impacto con arma calibre .38", "4 impactos con arma calibre .765"],
             "entrega": "Entrega de 1 a 2 días hábiles",
             "nota": "No se garantiza como balístico",
             "film_prices": {"nano": 7500000, "black_ceramic": 8000000, "3m_ir": 8500000,
                             "ceramic_i3": 8800000, "ceramic_i3_plus": 9000000, "huperoptik": 9000000}},
        ]
    },
    "ppf": {
        "name": "PPF",
        "services": [
            {"id": "ppf_full_body", "name": "Full Body"},
            {"id": "ppf_partes", "name": "Partes / Piezas"},
        ]
    },
    "accesorios": {
        "name": "Accesorios",
        # Grupos como en el formulario: select/single = una opción por grupo; multi = varias.
        "groups": ACCESSORY_GROUPS,
        # Lista plana de todas las opciones (pedidos de accesorios, inventario y despacho)
        "services": [{"id": o["id"], "name": o["name"], "group": g["id"]} for g in ACCESSORY_GROUPS for o in g["options"]],
    },
    "detailing": {
        "name": "Detailing",
        "services": [
            {"id": "polichado_profesional", "name": "Polichado Profesional"},
            {"id": "ceramico_3_anos", "name": "Cerámico 3 años", "default_price": 1500000, "min_price": 1300000},
            {"id": "ceramico_5_anos", "name": "Cerámico 5 años", "default_price": 2000000, "min_price": 1800000},
            {"id": "lavado", "name": "Lavado", "default_price": 60000, "min_price": 50000},
            {"id": "manto_1_ano_ceras", "name": "Manto 1 año (ceras)", "default_price": 800000, "min_price": 600000},
            {"id": "mantenimiento_manto_1_ano", "name": "Mantenimiento Manto 1 año", "default_price": 400000, "min_price": 300000},
            {"id": "mantenimiento_ceramico", "name": "Mantenimiento Cerámico 3 y 5 años", "default_price": 500000, "min_price": 400000},
            {"id": "lavado_chasis", "name": "Lavado Chasis"},
            {"id": "ceramico_cojineria", "name": "Cerámico Cojinería"},
            {"id": "ceramico_plasticos", "name": "Cerámico Plásticos"},
            {"id": "correccion_pintura", "name": "Corrección de Pintura"},
            {"id": "lavado_interior", "name": "Lavado Interior"},
            {"id": "lavado_cojineria", "name": "Lavado Cojinería"},
            {"id": "ceramico_vidrios", "name": "Cerámico de Vidrios"},
        ]
    },
    "latoneria_pintura": {
        "name": "Latonería y Pintura",
        "services": [
            {"id": "correccion_farolas", "name": "Corrección de Farolas"},
            {"id": "pdr", "name": "PDR"},
            {"id": "latoneria", "name": "Latonería"},
        ]
    }
}

@api_router.get("/services/catalog")
async def get_services_catalog():
    """Get available services organized by category - prices are open/manual"""
    return SERVICES_CATALOG

@api_router.get("/services/catalog/flat")
async def get_services_catalog_flat():
    """Get flat list of all services for compatibility"""
    services = []
    for category_id, category in SERVICES_CATALOG.items():
        for service in category["services"]:
            services.append({
                "service": service["id"],
                "name": service["name"],
                "category": category["name"],
                "category_id": category_id,
                "suggested_price": 0  # Precio abierto
            })
    return services

# ==================== TIME SLOTS & AVAILABILITY ====================
# Configuración de franjas horarias
TIME_SLOTS_CONFIG = {
    "weekday": {  # Lunes a Viernes
        "operating_hours": {"start": "08:30", "end": "18:00"},
        "last_registration": "16:00",
        "slots": [
            {"id": "franja_1", "name": "Franja 1", "start": "08:30", "end": "11:30", "capacity": 20},
            {"id": "franja_2", "name": "Franja 2", "start": "11:30", "end": "14:30", "capacity": 10},
            {"id": "franja_3", "name": "Franja 3", "start": "14:30", "end": "16:00", "capacity": 10},
        ]
    },
    "saturday": {  # Sábados
        "operating_hours": {"start": "07:30", "end": "18:00"},
        "last_registration": "15:30",
        "slots": [
            {"id": "franja_1", "name": "Franja 1", "start": "07:30", "end": "11:00", "capacity": 20},
            {"id": "franja_2", "name": "Franja 2", "start": "11:00", "end": "14:00", "capacity": 12},
            {"id": "franja_3", "name": "Franja 3", "start": "14:00", "end": "15:30", "capacity": 8},
        ]
    },
    "sunday": None  # Cerrado
}

def get_day_config(date_str: str):
    """Get time slots configuration based on day of week"""
    date_obj = datetime.strptime(date_str, "%Y-%m-%d")
    day_of_week = date_obj.weekday()  # 0=Monday, 6=Sunday
    
    if day_of_week == 6:  # Domingo
        return None
    elif day_of_week == 5:  # Sábado
        return TIME_SLOTS_CONFIG["saturday"]
    else:  # Lunes a Viernes
        return TIME_SLOTS_CONFIG["weekday"]

# Postventa: máximo 2 citas por franja y no hay agenda los sábados
POSTVENTA_SLOT_CAPACITY = 2
POSTVENTA_CLOSED_MSG = "Los sábados no hay agenda de postventa"


def _postventa_day_closed(date_str: str) -> Optional[str]:
    """Mensaje si ese día no se agendan postventas (sábado y domingo)."""
    wd = datetime.strptime(date_str, "%Y-%m-%d").weekday()
    if wd == 5:
        return POSTVENTA_CLOSED_MSG
    if wd == 6:
        return "Domingos cerrado"
    return None


async def _check_postventa_slot(date_str: str, slot_id: Optional[str], exclude_order_id: Optional[str] = None):
    """Valida que la cita de postventa caiga en un día y una franja con cupo (máx. 2 por franja)."""
    try:
        closed = _postventa_day_closed(date_str)
    except ValueError:
        raise HTTPException(status_code=400, detail="Fecha inválida (formato YYYY-MM-DD)")
    if closed:
        raise HTTPException(status_code=400, detail=closed)
    if not slot_id or slot_id == "prioridad":
        raise HTTPException(status_code=400, detail="Las citas de postventa se agendan en una franja")
    q: Dict[str, Any] = {"date": date_str, "time_slot": slot_id, "is_postventa": True, "status": {"$nin": ["desistimiento"]}}
    if exclude_order_id:
        q["id"] = {"$ne": exclude_order_id}
    if await db.orders.count_documents(q) >= POSTVENTA_SLOT_CAPACITY:
        raise HTTPException(status_code=409, detail=f"Esa franja ya tiene {POSTVENTA_SLOT_CAPACITY} citas de postventa. Elige otra franja u otro día")


@api_router.get("/slots/availability")
async def get_slot_availability(date: str, kind: Optional[str] = None):
    """Get available time slots with remaining capacity for a specific date.
    kind=postventa: cupos de postventa (2 por franja, sábados sin agenda)."""
    # Validate date format
    try:
        date_obj = datetime.strptime(date, "%Y-%m-%d")
    except ValueError:
        raise HTTPException(status_code=400, detail="Formato de fecha inválido. Use YYYY-MM-DD")
    
    # Get day configuration
    day_config = get_day_config(date)
    is_pv = kind == "postventa"
    if is_pv and day_config is not None and date_obj.weekday() == 5:
        return {"date": date, "is_open": False, "message": POSTVENTA_CLOSED_MSG, "slots": [], "kind": "postventa"}
    
    # If Sunday, return closed message
    if day_config is None:
        return {
            "date": date,
            "is_open": False,
            "message": "Domingos cerrado",
            "slots": []
        }
    
    # Get booked counts for each slot on this date
    slots_with_availability = []
    
    for slot in day_config["slots"]:
        # Count orders for this slot on this date
        q = {
            "date": date,
            "time_slot": slot["id"],
            "status": {"$nin": ["desistimiento"]}  # Exclude withdrawn orders
        }
        if is_pv:
            q["is_postventa"] = True
        booked_count = await db.orders.count_documents(q)
        capacity = POSTVENTA_SLOT_CAPACITY if is_pv else slot["capacity"]
        
        remaining = capacity - booked_count
        
        slots_with_availability.append({
            "id": slot["id"],
            "name": slot["name"],
            "start": slot["start"],
            "end": slot["end"],
            "capacity": capacity,
            "booked": booked_count,
            "remaining": max(0, remaining),
            "available": remaining > 0
        })
    
    return {
        "date": date,
        "is_open": True,
        "operating_hours": day_config["operating_hours"],
        "last_registration": day_config["last_registration"],
        "slots": slots_with_availability,
        **({"kind": "postventa"} if is_pv else {}),
    }

@api_router.get("/")
async def root():
    return {"message": "Polarizados Manager API v2.0"}

@api_router.get("/time/colombia")
async def get_current_colombia_time():
    """Get current time in Colombia timezone"""
    colombia_time = get_colombia_time()
    return {
        "datetime": colombia_time.isoformat(),
        "date": colombia_time.strftime("%Y-%m-%d"),
        "time": colombia_time.strftime("%H:%M:%S"),
        "formatted": colombia_time.strftime("%d/%m/%Y %H:%M"),
        "timezone": "America/Bogota (UTC-5)"
    }

# ==================== ORDER HISTORY ====================
@api_router.get("/orders/{order_id}/service-info")
async def get_order_service_info(order_id: str, current_user: dict = Depends(get_current_user)):
    """Ver servicio: quién atendió la orden (asesor que agendó y que hizo el check-in, técnicos con su servicio,
    corte, calidad y entrega) con las fechas de cada etapa."""
    o = await db.orders.find_one({"id": order_id}, {"_id": 0, "qr_code": 0, "signature_url": 0, "inspection_photos": 0,
                                                    "profile_photo_url": 0, "service_completion_photos": 0})
    if not o:
        raise HTTPException(status_code=404, detail="Orden no encontrada")
    if current_user.get("role") == UserRole.TECNICO.value and current_user["id"] not in _order_tech_ids(o):
        raise HTTPException(status_code=403, detail="Esta orden no es tuya")
    ids = {o.get(k) for k in ("cutting_started_by", "cutting_completed_by", "created_by", "checkin_by_id") if o.get(k)}
    names = {u["id"]: u.get("name") for u in await db.users.find({"id": {"$in": list(ids)}}, {"_id": 0, "id": 1, "name": 1}).to_list(20)}
    assigned = await db.order_history.find_one({"order_id": order_id, "new_status": OrderStatus.EN_CORTE.value},
                                               {"_id": 0, "changed_by_name": 1, "created_at": 1}, sort=[("created_at", 1)])
    techs = [{"id": t.get("id"), "name": t.get("name"),
              "services": [TECH_SERVICE_AREAS.get(x, x) for x in (t.get("services") or [])]} for t in _order_techs(o)]
    who = lambda name, when, label: {"label": label, "name": name, "at": when}
    stages = [
        who(o.get("created_by_name") or names.get(o.get("created_by")), o.get("created_at"), "Agendó la cita (asesor)"),
        who(o.get("checkin_by_name") or names.get(o.get("checkin_by_id")), o.get("ingreso_at"), "Check-in (asesor)"),
        who((assigned or {}).get("changed_by_name"), o.get("assigned_at") or (assigned or {}).get("created_at"), "Asignó los técnicos"),
        who(names.get(o.get("cutting_completed_by")) or names.get(o.get("cutting_started_by")), o.get("cutting_completed_at"), "Corte de piezas"),
        who(o.get("material_delivered_by_name"), o.get("material_delivered_at"), "Entregó el material"),
        who(None, o.get("service_completed_at"), "Instalación terminada"),
        who(o.get("quality_by_name"), o.get("quality_checked_at"), "Control de calidad"),
        who(o.get("delivered_by_name"), o.get("delivered_at"), "Entregó el vehículo"),
    ]
    return {
        "id": o["id"], "order_code": o.get("order_code"), "status": o.get("status"),
        "client_name": o.get("client_name"), "client_phone": o.get("client_phone"),
        "plate": o.get("plate"), "brand": o.get("brand"), "model": o.get("model"),
        "date": o.get("date"), "scheduled_time": o.get("scheduled_time"),
        "services": [{"description": x.get("description") or x.get("service"), "price": x.get("price"),
                      "discount": x.get("discount"), "no_charge": x.get("no_charge")}
                     for x in (o.get("services") or []) if isinstance(x, dict)],
        "total": o.get("final_value") if o.get("final_value") is not None else o.get("negotiated_value"),
        "asesor": o.get("created_by_name") or names.get(o.get("created_by")),
        "asesor_checkin": o.get("checkin_by_name") or names.get(o.get("checkin_by_id")),
        "technicians": techs,
        "service_time_minutes": o.get("service_time_minutes"),
        "stages": [x for x in stages if x["name"] or x["at"]],
        "extra_ppf_cuts": [{"by": c.get("created_by_name"), "at": c.get("created_at"), "reason": c.get("reason"),
                            "lines": [f"{l['part']} {l['metros']} m" for l in c.get("lines") or []]}
                           for c in o.get("extra_ppf_cuts") or []],
    }


@api_router.get("/orders/{order_id}/history")
async def get_order_history(order_id: str, current_user: dict = Depends(get_current_user)):
    """Get complete history of an order for traceability"""
    history = await db.order_history.find({"order_id": order_id}, {"_id": 0}).sort("created_at", 1).to_list(100)
    return history

# ==================== SETTINGS ====================
class BookingPinUpdate(BaseModel):
    pin: str

@api_router.get("/settings/booking-pin")
async def get_booking_pin(current_user: dict = Depends(require_roles([UserRole.ADMIN], strict=True))):
    """Get the current booking confirmation PIN (admin only)."""
    settings = await db.settings.find_one({"key": "booking_pin"}, {"_id": 0})
    pin = (settings or {}).get("value", "00000")
    return {"pin": pin}

@api_router.put("/settings/booking-pin")
async def update_booking_pin(data: BookingPinUpdate, current_user: dict = Depends(require_roles([UserRole.ADMIN], strict=True))):
    """Update the booking confirmation PIN (admin only)."""
    pin = (data.pin or "").strip()
    if not pin or len(pin) < 4 or len(pin) > 10 or not pin.isdigit():
        raise HTTPException(status_code=400, detail="El PIN debe ser numérico de 4 a 10 dígitos")
    
    await db.settings.update_one(
        {"key": "booking_pin"},
        {"$set": {"key": "booking_pin", "value": pin, "updated_at": datetime.now(timezone.utc).isoformat(), "updated_by": current_user["id"]}},
        upsert=True
    )
    return {"message": "PIN actualizado correctamente", "pin": pin}


@api_router.get("/settings/completion-pin")
async def get_completion_pin(current_user: dict = Depends(require_roles([UserRole.ADMIN], strict=True))):
    """Get the service completion PIN (admin only)."""
    settings = await db.settings.find_one({"key": "completion_pin"}, {"_id": 0})
    pin = (settings or {}).get("value", "11111")
    return {"pin": pin}

@api_router.put("/settings/completion-pin")
async def update_completion_pin(data: BookingPinUpdate, current_user: dict = Depends(require_roles([UserRole.ADMIN], strict=True))):
    """Update the service completion PIN (admin only)."""
    pin = (data.pin or "").strip()
    if not pin or len(pin) < 4 or len(pin) > 10 or not pin.isdigit():
        raise HTTPException(status_code=400, detail="El PIN debe ser numérico de 4 a 10 dígitos")
    await db.settings.update_one(
        {"key": "completion_pin"},
        {"$set": {"key": "completion_pin", "value": pin, "updated_at": datetime.now(timezone.utc).isoformat(), "updated_by": current_user["id"]}},
        upsert=True
    )
    return {"message": "PIN de completar servicio actualizado correctamente", "pin": pin}

# ==================== PIN DE COORDINADOR: CORTES ADICIONALES DE PPF ====================
COORD_PIN_KEY = "ppf_extra_cut_pin"
COORD_PIN_MAX_FAILS = 5
COORD_PIN_LOCK_MINUTES = 5


@api_router.get("/settings/coordinator-pin")
async def get_coordinator_pin_status(current_user: dict = Depends(require_roles([UserRole.ADMIN, UserRole.COORDINADOR], strict=True))):
    """Si el PIN de coordinador (aprueba cortes adicionales de PPF) está configurado. El PIN no se muestra."""
    doc = await db.settings.find_one({"key": COORD_PIN_KEY}, {"_id": 0, "value_hash": 1, "updated_at": 1, "updated_by_name": 1})
    return {"configured": bool((doc or {}).get("value_hash")), "updated_at": (doc or {}).get("updated_at"),
            "updated_by_name": (doc or {}).get("updated_by_name")}


@api_router.put("/settings/coordinator-pin")
async def update_coordinator_pin(data: BookingPinUpdate, current_user: dict = Depends(require_roles([UserRole.ADMIN, UserRole.COORDINADOR], strict=True))):
    """Cambia el PIN de coordinador (4 a 10 dígitos). Se guarda cifrado."""
    pin = (data.pin or "").strip()
    if not pin.isdigit() or not 4 <= len(pin) <= 10:
        raise HTTPException(status_code=400, detail="El PIN debe ser numérico de 4 a 10 dígitos")
    await db.settings.update_one({"key": COORD_PIN_KEY}, {"$set": {
        "key": COORD_PIN_KEY, "value_hash": hash_password(pin), "fails": 0, "locked_until": None,
        "updated_at": datetime.now(timezone.utc).isoformat(), "updated_by": current_user["id"],
        "updated_by_name": current_user.get("name")}}, upsert=True)
    return {"message": "PIN de coordinador actualizado", "configured": True}


async def _verify_coordinator_pin(pin: str):
    """Valida el PIN de coordinador con bloqueo de 5 minutos tras 5 intentos fallidos."""
    doc = await db.settings.find_one({"key": COORD_PIN_KEY}, {"_id": 0})
    if not (doc or {}).get("value_hash"):
        raise HTTPException(status_code=400, detail="Falta configurar el PIN de coordinador en Configuración")
    now = datetime.now(timezone.utc)
    locked = doc.get("locked_until")
    if locked and datetime.fromisoformat(locked) > now:
        raise HTTPException(status_code=429, detail="PIN de coordinador bloqueado por intentos fallidos: espera unos minutos")
    if not pin or not verify_password(str(pin).strip(), doc["value_hash"]):
        fails = int(doc.get("fails") or 0) + 1
        upd = {"fails": fails}
        if fails >= COORD_PIN_MAX_FAILS:
            upd = {"fails": 0, "locked_until": (now + timedelta(minutes=COORD_PIN_LOCK_MINUTES)).isoformat()}
        await db.settings.update_one({"key": COORD_PIN_KEY}, {"$set": upd})
        raise HTTPException(status_code=400, detail="PIN de coordinador incorrecto")
    if doc.get("fails"):
        await db.settings.update_one({"key": COORD_PIN_KEY}, {"$set": {"fails": 0, "locked_until": None}})


# ==================== CALLBELL: LEADS CON CITA → AGENDAMIENTO ====================
CALLBELL_CONFIG_KEY = "callbell_config"
CALLBELL_POLL_SECONDS = 600  # revisión periódica por si se pierde un webhook
CALLBELL_LOOKBACK_DAYS = 30   # tope de la revisión
# Solo cuentan los formularios enviados desde esta fecha (hora de Colombia): pedido del 18-nov-2026 "desde ayer en adelante"
# Pedido del 11-dic-2026: desde hoy solo los leads de esta semana en adelante (lunes 7-dic-2026 00:00 en Colombia)
CALLBELL_LEADS_SINCE = datetime(2026, 12, 7, 5, 0, tzinfo=timezone.utc)
# Versión de la lectura de formularios: al cambiarla, la siguiente revisión vuelve a mirar todo desde CALLBELL_LEADS_SINCE
CALLBELL_PARSER_VERSION = 6  # v4: asesor · v5: sin frases como nombre · v6: marcas ("Huper Optik") no son nombre
_callbell_sync_lock = asyncio.Lock()
CALLBELL_CONTACT_EVENTS = {"contact_created", "contact_updated", "message_created"}


async def _callbell_config() -> dict:
    doc = await db.settings.find_one({"key": CALLBELL_CONFIG_KEY}, {"_id": 0}) or {}
    tag = doc.get("tag", callbell.DEFAULT_TAG) or ""
    # "AGENDADO BOGOTA NORT" es un equipo, no una etiqueta: si quedó guardado como etiqueta, no se exige
    if callbell._norm(tag) in (callbell._norm(callbell.DEFAULT_TEAM), callbell._norm(doc.get("team_name"))):
        tag = ""
    # Los leads salen siempre de un equipo: si quedó guardado "sin equipo", se usa AGENDADO BOGOTA NORT
    team_name = doc.get("team_name") or callbell.DEFAULT_TEAM
    return {"tag": tag, "team_uuid": doc.get("team_uuid") if doc.get("team_name") else None,
            "team_name": team_name,
            "fields": {**callbell.DEFAULT_FIELDS, **(doc.get("fields") or {})},
            "last_sync_at": doc.get("last_sync_at"), "last_sync_result": doc.get("last_sync_result"),
            "last_sync_scope": doc.get("last_sync_scope"), "last_sync_error": doc.get("last_sync_error")}


def _callbell_services(text: str, raw: str) -> List[Dict[str, Any]]:
    found = callbell.match_services(text, SERVICES_CATALOG)
    if not found:
        return [{"service": "por_definir", "price": 0, "description": f"Por definir - {raw or 'servicio del bot'}"}]
    out = []
    for svc, cat_name in found:
        price = float(svc.get("default_price") or 0)
        out.append({"service": svc["id"], "price": price, "description": f"{cat_name} - {svc.get('name')}".strip(" -"),
                    "list_price": price or None})
    return out


async def _callbell_advisor(assigned: Optional[str]) -> Optional[dict]:
    """Asesor dueño del lead: el usuario asignado en Callbell (su correo), buscado por el correo de Callbell
    que se vinculó en Configuración o por el correo de la app."""
    email = str(assigned or "").strip().lower()
    if not email:
        return None
    found = await db.users.find_one(
        {"role": {"$in": [UserRole.ASESOR.value, UserRole.ADMIN.value]}, "is_active": {"$ne": False},
         "$or": [{"callbell_email": email}, {"email": email}]},
        {"_id": 0, "id": 1, "name": 1, "role": 1}, sort=[("callbell_email", -1)])
    if found:
        return found
    # Cuenta creada con nombre de usuario (sin el correo de Callbell): se vincula sola si el nombre es el mismo
    agent = await db.callbell_agents.find_one({"email": email}, {"_id": 0, "name": 1})
    target = _plain_name((agent or {}).get("name"))
    if not target:
        return None
    same = [u async for u in db.users.find(
        {"role": UserRole.ASESOR.value, "is_active": {"$ne": False}, "callbell_email": {"$in": [None, ""]}},
        {"_id": 0, "id": 1, "name": 1, "role": 1}) if _plain_name(u.get("name")) == target]
    if len(same) != 1:
        return None
    await db.users.update_one({"id": same[0]["id"]}, {"$set": {"callbell_email": email}})
    logging.getLogger(__name__).info(f"[callbell] {same[0]['name']} vinculado con Callbell por su nombre")
    return same[0]


async def _callbell_agent_fields(contact: dict, agents: List[dict]) -> dict:
    """Quién atendió el chat (los asesores que escribieron, el más reciente primero) y a quién está asignado en Callbell.
    Los nombres de los asesores de Callbell se guardan por correo para poder nombrar al asignado."""
    names: List[str] = []
    for a in agents:
        if a.get("email") and a.get("name"):
            await db.callbell_agents.update_one({"email": a["email"]}, {"$set": {"email": a["email"], "name": a["name"]}}, upsert=True)
        if a.get("name") and a["name"] not in names:
            names.append(a["name"])
    email = str(contact.get("assignedUser") or "").strip().lower()
    assigned = None
    if email:
        known = await db.callbell_agents.find_one({"email": email}, {"_id": 0, "name": 1})
        app_user = await _callbell_advisor(email)
        assigned = (known or {}).get("name") or (app_user or {}).get("name") or email
    return {"attended_by_name": names[0] if names else None, "attended_by": names,
            "assigned_name": assigned, "agents_v": 1}


async def _alert_advisor_or_all(advisor: Optional[dict], title: str, message: str, order_id: Optional[str] = None):
    """Avisa solo al asesor dueño del lead. Si el lead todavía no tiene asesor en la app, avisa al administrador y al
    coordinador (nunca a los demás asesores: cada asesor ve solo sus propios leads)."""
    if not advisor:
        await create_alert("admin", AlertType.CITA_CALLBELL, title, message, order_id)
        await create_alert("coordinador", AlertType.CITA_CALLBELL, title, message, order_id)
        return
    await db.alerts.insert_one({"id": str(uuid.uuid4()), "recipient_id": advisor["id"], "alert_type": AlertType.CITA_CALLBELL.value,
                                "title": title, "message": message, "order_id": order_id, "read": False,
                                "created_at": datetime.now(timezone.utc).isoformat()})


async def _callbell_import_contact(contact: dict, cfg: dict, read_chat: bool = True, notify: bool = True) -> str:
    """Deja el contacto (del equipo y con la etiqueta configurados) como lead por ingresar a Agendamiento, con los datos
    del formulario de agendamiento diligenciado en el chat (nombre, vehículo, placa, celular, correo, servicio, valor
    pactado y método de pago) y, si falta algo, lo que el cliente escribió suelto.
    No crea la cita: el asesor o el coordinador la agenda desde "Leads de Callbell"."""
    cuuid = contact.get("uuid")
    if not cuuid or not callbell.has_tag(contact, cfg["tag"]):
        return "sin_etiqueta"
    if cfg.get("team_uuid") and callbell.contact_team_uuid(contact) != cfg["team_uuid"]:
        return "otro_equipo"
    existing = await db.callbell_leads.find_one({"uuid": cuuid}, {"_id": 0, "status": 1, "chat": 1, "discarded_by_name": 1,
                                                                   "agents_v": 1, "order_id": 1, "name": 1})
    auto_discarded = existing and existing.get("status") == "descartado" and \
        str(existing.get("discarded_by_name") or "").startswith("Formulario anterior")
    if existing and existing.get("status") in ("agendado", "descartado") and not auto_discarded:
        bad = existing.get("name")
        if existing.get("status") == "agendado" and callbell.looks_like_phrase(bad) and contact.get("name"):
            # El nombre se había tomado de una frase del chat: se pone el nombre del cliente en Callbell
            await db.callbell_leads.update_one({"uuid": cuuid}, {"$set": {"name": contact["name"], "fields.nombre": contact["name"]}})
            if existing.get("order_id"):
                await db.orders.update_one({"id": existing["order_id"], "client_name": bad}, {"$set": {"client_name": contact["name"]}})
        if existing.get("status") == "agendado" and not existing.get("agents_v"):
            # Leads ya agendados: solo se completa quién atendió el chat y quién está asignado
            agents: List[dict] = []
            try:
                await callbell.chat_messages(cuuid, since=CALLBELL_LEADS_SINCE, agents=agents)
                info = await _callbell_agent_fields(contact, agents)
                await db.callbell_leads.update_one({"uuid": cuuid}, {"$set": info})
                if existing.get("order_id"):
                    await db.orders.update_one({"id": existing["order_id"]}, {"$set": {
                        "callbell_attended_by": info["attended_by_name"], "callbell_assigned_name": info["assigned_name"]}})
            except Exception as e:
                logging.getLogger(__name__).warning(f"[callbell] no se pudo leer el asesor de {cuuid}: {e}")
        return "ya_importado"
    now = datetime.now(timezone.utc).isoformat()
    custom = callbell.read_fields(contact, cfg["fields"])
    chat = (existing or {}).get("chat") or {}
    agents: List[dict] = []
    if read_chat or not existing:
        try:
            chat = callbell.parse_chat(await callbell.chat_messages(cuuid, since=CALLBELL_LEADS_SINCE, agents=agents), SERVICES_CATALOG)
        except Exception as e:
            logging.getLogger(__name__).warning(f"[callbell] no se pudo leer el chat de {cuuid}: {e}")
    # Solo es lead el contacto que ya tiene el formulario de agendamiento diligenciado en el chat (desde hoy)
    if not chat.get("formulario"):
        if existing and existing.get("status") == "pendiente":
            await db.callbell_leads.update_one({"uuid": cuuid}, {"$set": {"status": "descartado", "discarded_by_name": "Formulario anterior a la fecha de inicio",
                                                                          "updated_at": now}})
        return "sin_formulario"
    # Lo escrito en el chat manda; los campos personalizados completan lo que falte
    f = {**{k: v for k, v in custom.items() if v}, **{k: v for k, v in chat.items() if v not in (None, "")}}
    if callbell.looks_like_phrase(f.get("nombre")):
        f.pop("nombre")
    if not f.get("nombre") and contact.get("name"):
        f["nombre"] = contact["name"]
    missing = [label for key, label in (("placa", "placa"), ("servicio", "servicio")) if not f.get(key)]
    advisor = await _callbell_advisor(contact.get("assignedUser"))
    team = contact.get("team") if isinstance(contact.get("team"), dict) else {}
    lead = {
        "uuid": cuuid, "name": (f.get("nombre") if not callbell.looks_like_phrase(f.get("nombre")) else None) or contact.get("name"),
        "contact_name": contact.get("name"),
        "phone": f.get("telefono") or contact.get("phoneNumber"), "fields": f, "chat": chat,
        "tags": contact.get("tags") or [], "team_name": team.get("name"), "href": contact.get("href"),
        "conversation_href": contact.get("conversationHref"), "assigned_user": contact.get("assignedUser"),
        "contact_created_at": contact.get("createdAt"), "updated_at": now,
        "advisor_id": (advisor or {}).get("id"), "advisor_name": (advisor or {}).get("name"),
        "status": "pendiente", "problem": f"Falta {' y '.join(missing)} en el chat" if missing else None,
        "form_since": CALLBELL_LEADS_SINCE.isoformat(),  # leído con la regla "solo formularios desde el 18-nov"
    }
    if read_chat or not existing:
        lead.update(await _callbell_agent_fields(contact, agents))
    await db.callbell_leads.update_one({"uuid": cuuid}, {"$set": lead, "$setOnInsert": {"created_at": now}}, upsert=True)
    if not existing and notify:
        resumen = " · ".join(x for x in (f.get("placa"), f.get("servicio_nombre") or f.get("servicio"),
                                         f"${int(f['valor']):,}".replace(",", ".") if f.get("valor") else None) if x)
        await _alert_advisor_or_all(advisor, f"Lead por agendar: {lead['name'] or lead['phone']}",
                                    (resumen + ". " if resumen else "") + "Agéndalo en Agendamiento → Clientes Bot.")
    return "pendiente"


async def _callbell_team(cfg: dict) -> dict:
    """El equipo configurado se guarda por nombre; su uuid se busca en Callbell la primera vez."""
    if cfg.get("team_uuid") or not cfg.get("team_name"):
        return cfg
    team = callbell.find_team(await callbell.list_teams(), cfg["team_name"])
    if not team:
        raise RuntimeError(f"No existe el equipo \"{cfg['team_name']}\" en Callbell")
    await db.settings.update_one({"key": CALLBELL_CONFIG_KEY}, {"$set": {
        "key": CALLBELL_CONFIG_KEY, "team_uuid": team["uuid"], "team_name": team["name"]}}, upsert=True)
    return {**cfg, "team_uuid": team["uuid"], "team_name": team["name"]}


async def _callbell_sync(full: bool = False) -> dict:
    """Revisa los contactos del equipo (y etiqueta) configurados y deja como leads los que tienen el formulario.
    La primera vez (o full) mira los últimos 30 días; después, solo quien escribió desde la revisión anterior."""
    cfg = await _callbell_team(await _callbell_config())
    if not cfg.get("team_uuid") and not cfg.get("tag"):
        raise RuntimeError("Elige el equipo de Callbell en Configuración")
    counts: Dict[str, int] = {}
    start = max(datetime.now(timezone.utc) - timedelta(days=CALLBELL_LOOKBACK_DAYS), CALLBELL_LEADS_SINCE)
    # Si cambió el equipo o la etiqueta (o es la primera vez con esta versión), se revisan de nuevo los 30 días
    scope = f"{cfg.get('team_uuid')}|{callbell._norm(cfg.get('tag'))}|formulario-v{CALLBELL_PARSER_VERSION}|{CALLBELL_LEADS_SINCE.date()}"
    last = callbell.parse_iso(cfg.get("last_sync_at")) if not full and cfg.get("last_sync_scope") == scope else None
    if last and last > start:
        start = last - timedelta(minutes=15)
    contacts = await callbell.list_tagged_contacts(cfg["tag"], cfg.get("team_uuid"), start.strftime("%Y-%m-%dT%H:%M:%SZ"))
    new_uuids: List[str] = []
    for c in contacts:
        try:
            existed = await db.callbell_leads.find_one({"uuid": c.get("uuid")}, {"_id": 1})
            r = await _callbell_import_contact(c, cfg, notify=False)
            if r == "pendiente" and not existed:
                r = "nuevo"
                new_uuids.append(c.get("uuid"))
        except Exception as e:  # un lead con problema no detiene a los demás
            logging.getLogger(__name__).warning(f"[callbell] lead {c.get('uuid')}: {e}")
            r = "error"
        counts[r] = counts.get(r, 0) + 1
    try:
        await _callbell_relink_leads()
    except Exception as e:
        logging.getLogger(__name__).warning(f"[callbell] asignar leads a su asesor: {e}")
    nuevos = counts.get("nuevo", 0)
    if nuevos:
        # Cada asesor recibe solo el aviso de sus propios leads; el coordinador y el administrador, el total
        per_advisor: Dict[str, int] = {}
        async for l in db.callbell_leads.find({"uuid": {"$in": new_uuids}}, {"_id": 0, "advisor_id": 1}):
            if l.get("advisor_id"):
                per_advisor[l["advisor_id"]] = per_advisor.get(l["advisor_id"], 0) + 1
        now_iso = datetime.now(timezone.utc).isoformat()
        for adv_id, n in per_advisor.items():
            await db.alerts.insert_one({"id": str(uuid.uuid4()), "recipient_id": adv_id, "alert_type": AlertType.CITA_CALLBELL.value,
                                        "title": f"{n} lead(s) nuevo(s) de Callbell para ti",
                                        "message": "Están en Agendamiento → Clientes Bot → Por ingresar.",
                                        "order_id": None, "read": False, "created_at": now_iso})
        for role in ("coordinador", "admin"):
            await create_alert(role, AlertType.CITA_CALLBELL, f"{nuevos} lead(s) nuevo(s) de Callbell",
                               "Están en Agendamiento → Clientes Bot → Por ingresar.")
    result = {"revisados": len(contacts), "citas_nuevas": 0, "nuevos": nuevos, "sin_formulario": counts.get("sin_formulario", 0),
              "sin_etiqueta": counts.get("sin_etiqueta", 0), "otro_equipo": counts.get("otro_equipo", 0),
              "leads": counts.get("pendiente", 0) + nuevos, "pendientes": counts.get("pendiente", 0) + nuevos,
              "ya_importados": counts.get("ya_importado", 0), "errores": counts.get("error", 0)}
    try:
        # Leads que llegaron antes de que el asesor tuviera su cuenta vinculada: pasan a su cuenta
        result["reasignados"] = await _callbell_relink_leads()
    except Exception as e:
        logging.getLogger(__name__).warning(f"[callbell] no se pudieron reasignar leads: {e}")
    await db.settings.update_one({"key": CALLBELL_CONFIG_KEY}, {"$set": {
        "key": CALLBELL_CONFIG_KEY, "last_sync_at": datetime.now(timezone.utc).isoformat(), "last_sync_result": result,
        "last_sync_scope": scope, "last_sync_error": None}}, upsert=True)
    return result


@api_router.post("/integrations/callbell/webhook")
async def callbell_webhook(request: Request):
    """Webhook de Callbell. Solo se usa el uuid del contacto: los datos se leen de la API de Callbell,
    así que un aviso falso no puede inventar una cita. Si hay secreto configurado, se verifica la firma."""
    raw = await request.body()
    secret = callbell.webhook_secret()
    if secret and not callbell.verify_signature(raw, request.headers.get("X-Callbell-Signature", ""), secret):
        raise HTTPException(status_code=401, detail="Firma inválida")
    try:
        body = json.loads(raw.decode("utf-8") or "{}")
    except ValueError:
        raise HTTPException(status_code=400, detail="JSON inválido")
    event, payload = body.get("event"), body.get("payload") or {}
    if event not in CALLBELL_CONTACT_EVENTS or not callbell.api_token():
        return {"ok": True, "ignored": True}
    cuuid = payload.get("uuid") if event.startswith("contact") else (payload.get("contact") or {}).get("uuid")
    if not cuuid or not re.fullmatch(r"[A-Za-z0-9_-]{8,64}", cuuid):
        return {"ok": True, "ignored": True}
    # Mensajes: solo si el contacto aún no tiene cita creada (evita consultar Callbell en cada mensaje)
    lead = await db.callbell_leads.find_one({"uuid": cuuid}, {"_id": 0, "status": 1})
    if lead and lead.get("status") in ("agendado", "descartado"):
        return {"ok": True, "result": "ya_importado"}
    try:
        cfg = await _callbell_team(await _callbell_config())
        # Mensajes de contactos de otro equipo: se ignoran sin consultar Callbell
        hint = payload if event.startswith("contact") else (payload.get("contact") or {})
        if cfg.get("team_uuid") and isinstance(hint.get("team"), dict) and hint["team"].get("uuid") not in (None, cfg["team_uuid"]):
            return {"ok": True, "ignored": True}
        contact = await callbell.get_contact(cuuid)
        result = await _callbell_import_contact(contact or {}, cfg)
    except Exception as e:
        logging.getLogger(__name__).warning(f"[callbell] webhook {event} {cuuid}: {e}")
        raise HTTPException(status_code=502, detail="No se pudo leer el contacto en Callbell")
    return {"ok": True, "result": result}


class CallbellConfigUpdate(BaseModel):
    tag: Optional[str] = None
    team_uuid: Optional[str] = None   # "" = cualquier equipo
    team_name: Optional[str] = None
    fields: Optional[Dict[str, str]] = None


@api_router.get("/integrations/callbell/status")
async def callbell_status(current_user: dict = Depends(require_roles([UserRole.ADMIN], strict=True))):
    cfg = await _callbell_config()
    if callbell.api_token():
        try:
            cfg = await _callbell_team(cfg)
        except Exception as e:
            cfg = {**cfg, "team_error": str(e)}
    counts = {s: await db.callbell_leads.count_documents({"status": s, **({"form_since": CALLBELL_LEADS_SINCE.isoformat()} if s == "pendiente" else {})})
              for s in ("agendado", "pendiente", "descartado")}
    return {**cfg, "token_configured": bool(callbell.api_token()), "secret_configured": bool(callbell.webhook_secret()),
            "webhook_path": "/api/integrations/callbell/webhook", "events": sorted(CALLBELL_CONTACT_EVENTS),
            "poll_minutes": CALLBELL_POLL_SECONDS // 60, "leads": counts, "field_labels": {
                "fecha": "Fecha de la cita", "hora": "Hora de la cita", "placa": "Placa", "marca": "Marca", "modelo": "Modelo",
                "servicio": "Servicio", "cedula": "Cédula", "email": "Correo"}}


@api_router.put("/integrations/callbell/config")
async def callbell_update_config(data: CallbellConfigUpdate, current_user: dict = Depends(require_roles([UserRole.ADMIN], strict=True))):
    upd: Dict[str, Any] = {"key": CALLBELL_CONFIG_KEY, "updated_at": datetime.now(timezone.utc).isoformat()}
    if data.tag is not None:
        upd["tag"] = data.tag.strip()[:80]
    if data.fields is not None:
        upd["fields"] = {k: str(v).strip()[:80] for k, v in data.fields.items() if k in callbell.DEFAULT_FIELDS and str(v).strip()}
    if data.team_uuid is not None:
        upd["team_uuid"] = data.team_uuid.strip()[:64] or None
        upd["team_name"] = (data.team_name or "").strip()[:80] or None
    await db.settings.update_one({"key": CALLBELL_CONFIG_KEY}, {"$set": upd}, upsert=True)
    return {"message": "Configuración de Callbell guardada"}


@api_router.get("/integrations/callbell/teams")
async def callbell_teams(current_user: dict = Depends(require_roles([UserRole.ADMIN], strict=True))):
    """Equipos de Callbell, para elegir de cuál se toman los leads."""
    if not callbell.api_token():
        raise HTTPException(status_code=400, detail="Falta CALLBELL_API_TOKEN en las variables del servidor")
    try:
        return await callbell.list_teams()
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"No se pudo consultar Callbell: {e}")


@api_router.get("/integrations/callbell/fields")
async def callbell_field_names(current_user: dict = Depends(require_roles([UserRole.ADMIN], strict=True))):
    """Nombres de los campos personalizados que traen los leads con la etiqueta (para configurar cuál es cuál)."""
    if not callbell.api_token():
        raise HTTPException(status_code=400, detail="Falta CALLBELL_API_TOKEN en las variables del servidor")
    try:
        cfg = await _callbell_team(await _callbell_config())
        contacts = await callbell.list_tagged_contacts(cfg["tag"], cfg.get("team_uuid"))
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"No se pudo consultar Callbell: {e}")
    names: Dict[str, int] = {}
    for c in contacts:
        for k, v in (c.get("customFields") or {}).items():
            if v not in (None, "", []):
                names[k] = names.get(k, 0) + 1
    return {"contacts": len(contacts), "fields": [{"name": k, "count": n} for k, n in sorted(names.items(), key=lambda x: -x[1])]}


@api_router.post("/integrations/callbell/sync")
async def callbell_sync_now(full: bool = False, current_user: dict = Depends(require_roles([UserRole.ADMIN, UserRole.ASESOR, UserRole.COORDINADOR]))):
    if not callbell.api_token():
        raise HTTPException(status_code=400, detail="Falta CALLBELL_API_TOKEN en las variables del servidor")
    if _callbell_sync_lock.locked():
        return {"started": False, "running": True, "message": "Ya se está sincronizando con Callbell; los leads aparecen en unos minutos"}

    async def run():
        async with _callbell_sync_lock:
            try:
                result = await _callbell_sync(full=full)
                logging.getLogger(__name__).info(f"[callbell] sincronización: {result}")
            except Exception as e:
                logging.getLogger(__name__).warning(f"[callbell] sincronización: {e}")
                await db.settings.update_one({"key": CALLBELL_CONFIG_KEY}, {"$set": {"last_sync_error": str(e)[:300]}}, upsert=True)
    asyncio.create_task(run())
    return {"started": True, "message": "Sincronizando con Callbell; los leads aparecen en unos minutos"}


@api_router.get("/integrations/callbell/leads")
async def callbell_leads(status: str = "pendiente", current_user: dict = Depends(require_roles([UserRole.ADMIN, UserRole.ASESOR, UserRole.COORDINADOR]))):
    """Leads de Callbell. El administrador y el coordinador ven todos; cada asesor ve solo los suyos
    (los que tiene asignados en Callbell)."""
    query: Dict[str, Any] = {"status": status}
    if status == "pendiente":
        # Solo los formularios desde la fecha de inicio (esta semana en adelante); los anteriores no se muestran
        query["form_since"] = CALLBELL_LEADS_SINCE.isoformat()
    else:
        # Agendados: solo los de citas desde la fecha de inicio
        query["order_date"] = {"$gte": (CALLBELL_LEADS_SINCE - timedelta(hours=5)).strftime("%Y-%m-%d")}
    if current_user.get("role") == UserRole.ASESOR.value:
        mine: List[dict] = [{"advisor_id": current_user["id"]}]
        for e in {str(current_user.get(k) or "").strip().lower() for k in ("callbell_email", "email")} - {""}:
            # Asignado en Callbell a su correo y sin otra cuenta de la app como dueña
            mine.append({"assigned_user": {"$regex": f"^{re.escape(e)}$", "$options": "i"},
                         "advisor_id": {"$in": [None, "", current_user["id"]]}})
        query["$or"] = mine
    leads = await db.callbell_leads.find(query, {"_id": 0}).sort("updated_at", -1).to_list(300)
    missing = {str(l.get("assigned_user") or "").lower() for l in leads if l.get("assigned_user") and not l.get("assigned_name")}
    if missing:
        names = {a["email"]: a["name"] async for a in db.callbell_agents.find({"email": {"$in": list(missing)}}, {"_id": 0})}
        for l in leads:
            if l.get("assigned_user") and not l.get("assigned_name"):
                l["assigned_name"] = names.get(str(l["assigned_user"]).lower())
    if status == "agendado":
        orders = {o["id"]: o for o in await db.orders.find(
            {"id": {"$in": [l.get("order_id") for l in leads if l.get("order_id")]}},
            {"_id": 0, "id": 1, "order_code": 1, "date": 1, "scheduled_time": 1, "status": 1, "plate": 1}).to_list(300)}
        for l in leads:
            o = orders.get(l.get("order_id")) or {}
            l.update({"order_code": o.get("order_code") or l.get("order_code"), "order_date": o.get("date") or l.get("order_date"),
                      "order_time": o.get("scheduled_time") or l.get("order_time"), "order_status": o.get("status"),
                      "order_plate": o.get("plate")})
    return leads


@api_router.get("/integrations/callbell/me")
async def callbell_me(current_user: dict = Depends(require_roles([UserRole.ADMIN, UserRole.ASESOR, UserRole.COORDINADOR]))):
    """Si la cuenta del asesor está vinculada con su usuario de Callbell (si no, no le llegan sus leads)."""
    email = str(current_user.get("callbell_email") or "").lower()
    if not email and await db.callbell_agents.find_one({"email": str(current_user.get("email") or "").lower()}, {"_id": 1}):
        email = str(current_user.get("email")).lower()
    return {"linked": bool(email), "callbell_email": email or None,
            "since": (CALLBELL_LEADS_SINCE - timedelta(hours=5)).strftime("%Y-%m-%d")}


class PastedClientText(BaseModel):
    text: str


@api_router.post("/integrations/callbell/parse-text")
async def callbell_parse_text(data: PastedClientText, current_user: dict = Depends(require_roles([UserRole.ADMIN, UserRole.ASESOR, UserRole.COORDINADOR]))):
    """Lee los datos del cliente pegados en Nueva Cita (el formulario del chat o los datos copiados de un lead):
    nombre, celular, correo, cédula, placa, vehículo, servicio, valor y método de pago."""
    text = (data.text or "").strip()[:5000]
    if not text:
        raise HTTPException(status_code=400, detail="Pega los datos del cliente")
    f = callbell.parse_chat([(text, True)], SERVICES_CATALOG)
    if not f.get("formulario"):
        # Datos sueltos (uno por línea, con o sin etiqueta)
        f = callbell.parse_customer_data([text], SERVICES_CATALOG)
    if callbell.looks_like_phrase(f.get("nombre")):
        f.pop("nombre", None)
    f.pop("formulario", None)
    f.pop("respuesta_a_plantilla", None)
    if not any(f.get(k) for k in ("nombre", "telefono", "email", "placa", "servicio", "marca")):
        raise HTTPException(status_code=422, detail="No se encontraron datos del cliente en el texto")
    return f


@api_router.post("/integrations/callbell/leads/{lead_uuid}/discard")
async def callbell_discard_lead(lead_uuid: str, current_user: dict = Depends(require_roles([UserRole.ADMIN, UserRole.ASESOR, UserRole.COORDINADOR]))):
    q: Dict[str, Any] = {"uuid": lead_uuid, "status": "pendiente"}
    if current_user.get("role") == UserRole.ASESOR.value:
        q["advisor_id"] = current_user["id"]  # un asesor solo descarta sus propios leads
    res = await db.callbell_leads.update_one(q, {"$set": {
        "status": "descartado", "discarded_by_name": current_user.get("name"),
        "updated_at": datetime.now(timezone.utc).isoformat()}})
    if not res.matched_count:
        raise HTTPException(status_code=404, detail="Lead no encontrado")
    return {"message": "Lead descartado"}


async def _callbell_relink_leads() -> int:
    """Pone cada lead (por ingresar o agendado) a nombre del asesor de la app que lo tiene asignado en Callbell.
    Sirve cuando se crea o se vincula la cuenta del asesor después de que llegó el lead."""
    changed = 0
    for email in await db.callbell_leads.distinct("assigned_user", {"status": {"$in": ["pendiente", "agendado"]}}):
        if not email:
            continue
        adv = await _callbell_advisor(email)
        if not adv:
            continue
        res = await db.callbell_leads.update_many(
            {"assigned_user": {"$regex": f"^{re.escape(str(email).strip())}$", "$options": "i"},
             "status": {"$in": ["pendiente", "agendado"]}, "advisor_id": {"$ne": adv["id"]}},
            {"$set": {"advisor_id": adv["id"], "advisor_name": adv["name"]}})
        changed += res.modified_count
    return changed


async def _callbell_agent_rows() -> List[dict]:
    """Asesores que aparecen en Callbell (asignados a los contactos o que escribieron en los chats), con su cuenta en la app."""
    names = {a["email"]: a.get("name") async for a in db.callbell_agents.find({}, {"_id": 0})}
    for email in await db.callbell_leads.distinct("assigned_user"):
        e = str(email or "").strip().lower()
        if e:
            names.setdefault(e, None)
    rows = []
    for email, name in names.items():
        assigned = await db.callbell_leads.count_documents({"assigned_user": {"$in": [email, email.upper()]}})
        pending = await db.callbell_leads.count_documents({"assigned_user": email, "status": "pendiente",
                                                           "form_since": CALLBELL_LEADS_SINCE.isoformat()})
        user = await db.users.find_one({"is_active": {"$ne": False}, "$or": [{"callbell_email": email}, {"email": email}]},
                                       {"_id": 0, "id": 1, "name": 1, "role": 1, "email": 1})
        rows.append({"email": email, "name": name or email.split("@")[0], "leads": assigned, "pendientes": pending,
                     "user": user, "ok": bool(user and user.get("role") in (UserRole.ASESOR.value, UserRole.ADMIN.value))})
    return sorted(rows, key=lambda r: (r["ok"], -r["leads"], r["name"].lower()))


@api_router.get("/integrations/callbell/agents")
async def callbell_agents(current_user: dict = Depends(require_roles([UserRole.ADMIN], strict=True))):
    """Asesores de Callbell y si ya tienen cuenta de asesor en la app (los que no, hay que crearlos)."""
    return await _callbell_agent_rows()


def _temp_password() -> str:
    """Contraseña temporal fácil de dictar (sin 0/O ni 1/l): Pya-XXXX-0000."""
    import secrets as _secrets
    letters = "ABCDEFGHJKMNPQRSTUVWXYZ"
    digits = "23456789"
    return "Pya-" + "".join(_secrets.choice(letters) for _ in range(4)) + "-" + "".join(_secrets.choice(digits) for _ in range(4))


@api_router.post("/integrations/callbell/agents/create-missing")
async def callbell_create_missing_agents(current_user: dict = Depends(require_roles([UserRole.ADMIN], strict=True))):
    """Crea la cuenta de asesor de cada asesor de Callbell que no tiene: usuario = su correo de Callbell,
    contraseña temporal que solo ve el administrador (una vez) y que el asesor cambia al entrar."""
    created = []
    for row in await _callbell_agent_rows():
        if row["ok"] or row.get("user") or await db.users.find_one({"email": row["email"]}, {"_id": 1}):
            continue
        password = _temp_password()
        await db.users.insert_one({
            "id": str(uuid.uuid4()), "email": row["email"], "password": hash_password(password), "name": row["name"],
            "role": UserRole.ASESOR.value, "phone": None, "callbell_email": row["email"], "must_change_password": True,
            "created_at": datetime.now(timezone.utc).isoformat(), "created_by": current_user["id"],
        })
        created.append({"name": row["name"], "email": row["email"], "password": password, "leads": row["leads"]})
    moved = await _callbell_relink_leads() if created else 0
    return {"created": created, "leads_moved": moved,
            "message": f"{len(created)} cuenta(s) de asesor creada(s)" if created else "No faltan cuentas de asesor"}


class CallbellAgentAccount(BaseModel):
    email: str                      # correo del asesor en Callbell
    name: str
    password: Optional[str] = None  # para crear la cuenta nueva
    user_id: Optional[str] = None   # o vincular una cuenta de asesor que ya existe


@api_router.post("/integrations/callbell/agents/account")
async def callbell_agent_account(data: CallbellAgentAccount, current_user: dict = Depends(require_roles([UserRole.ADMIN], strict=True))):
    """Crea la cuenta de asesor de un asesor de Callbell (con su mismo correo) o la vincula a una que ya existe,
    y le pasa sus leads."""
    email = (data.email or "").strip().lower()
    if not re.match(r"[^@\s]+@[^@\s]+\.[^@\s]+$", email):
        raise HTTPException(status_code=400, detail="Correo inválido")
    if data.user_id:
        user = await db.users.find_one({"id": data.user_id, "role": UserRole.ASESOR.value}, {"_id": 0, "id": 1, "name": 1})
        if not user:
            raise HTTPException(status_code=404, detail="Asesor no encontrado")
        await db.users.update_many({"callbell_email": email, "id": {"$ne": user["id"]}}, {"$set": {"callbell_email": None}})
        await db.users.update_one({"id": user["id"]}, {"$set": {"callbell_email": email}})
        msg = f"{user['name']} quedó vinculado con Callbell"
    else:
        name = (data.name or "").strip()
        if len(name) < 3:
            raise HTTPException(status_code=400, detail="Escribe el nombre del asesor")
        if not data.password or len(data.password) < 6:
            raise HTTPException(status_code=400, detail="La contraseña debe tener al menos 6 caracteres")
        if await db.users.find_one({"email": email}, {"_id": 1}):
            raise HTTPException(status_code=400, detail="Ya hay una cuenta con ese correo: vincúlala en vez de crear otra")
        await db.users.insert_one({
            "id": str(uuid.uuid4()), "email": email, "password": hash_password(data.password), "name": name,
            "role": UserRole.ASESOR.value, "phone": None, "callbell_email": email,
            "created_at": datetime.now(timezone.utc).isoformat(), "created_by": current_user["id"],
        })
        msg = f"Cuenta de asesor creada para {name}"
    moved = await _callbell_relink_leads()
    return {"message": msg + (f" · {moved} lead(s) pasaron a su sesión" if moved else ""), "leads_moved": moved}


class CallbellAdvisorEmails(BaseModel):
    emails: Dict[str, str]  # {user_id: correo con el que el asesor está en Callbell ("" = usar el de la app)}


@api_router.get("/integrations/callbell/advisors")
async def callbell_advisors(current_user: dict = Depends(require_roles([UserRole.ADMIN], strict=True))):
    users = await db.users.find({"role": UserRole.ASESOR.value, "is_active": {"$ne": False}},
                                {"_id": 0, "id": 1, "name": 1, "email": 1, "callbell_email": 1}).sort("name", 1).to_list(200)
    for u in users:
        u["leads"] = await db.callbell_leads.count_documents({"advisor_id": u["id"]})
    return users


@api_router.put("/integrations/callbell/advisors")
async def callbell_set_advisors(data: CallbellAdvisorEmails, current_user: dict = Depends(require_roles([UserRole.ADMIN], strict=True))):
    for user_id, email in data.emails.items():
        email = (email or "").strip().lower()
        if email and not re.match(r"[^@\s]+@[^@\s]+\.[^@\s]+$", email):
            raise HTTPException(status_code=400, detail=f"Correo inválido: {email}")
        await db.users.update_one({"id": user_id, "role": UserRole.ASESOR.value},
                                  {"$set": {"callbell_email": email or None}})
    moved = await _callbell_relink_leads()
    return {"message": "Asesores vinculados con Callbell" + (f" · {moved} lead(s) pasaron a su asesor" if moved else "")}


async def _callbell_poll_loop():
    await asyncio.sleep(30)
    while True:
        if callbell.api_token() and not _callbell_sync_lock.locked():
            try:
                async with _callbell_sync_lock:
                    result = await _callbell_sync()
                logging.getLogger(__name__).info(f"[callbell] revisión periódica: {result}")
            except Exception as e:
                logging.getLogger(__name__).warning(f"[callbell] revisión periódica: {e}")
        await asyncio.sleep(CALLBELL_POLL_SECONDS)


@app.on_event("startup")
async def start_callbell_poll():
    asyncio.create_task(_callbell_poll_loop())


# ==================== SEED DATA ====================
def _require_seed_enabled():
    # Public seed endpoints only work when ALLOW_SEED=true (keep it off in production)
    if os.environ.get('ALLOW_SEED', '').lower() != 'true':
        raise HTTPException(status_code=403, detail="Seed deshabilitado")

@api_router.post("/seed/users")
async def seed_test_users():
    """Create test users for each role (only works if users don't exist)"""
    _require_seed_enabled()
    test_users = [
        {"email": "admin@polarizadosya.com", "name": "Admin PolarizadosYA", "role": "admin", "password": "admin123"},
        {"email": "asesor@polarizadosya.com", "name": "Carlos Asesor", "role": "asesor", "password": "asesor123"},
        {"email": "coordinador@polarizadosya.com", "name": "Maria Coordinadora", "role": "coordinador", "password": "coord123"},
        {"email": "tecnico@polarizadosya.com", "name": "Juan Técnico", "role": "tecnico", "password": "tecnico123"},
        {"email": "tecnico2@polarizadosya.com", "name": "Pedro Técnico", "role": "tecnico", "password": "tecnico123"},
        {"email": "facturacion@polarizadosya.com", "name": "Ana Facturación", "role": "facturacion", "password": "factura123"},
        {"email": "corte@polarizadosya.com", "name": "Luis Corte", "role": "corte", "password": "corte123"},
        {"email": "accesorios@polarizadosya.com", "name": "Bodega Accesorios", "role": "accesorios", "password": "accesorios123"},
        {"email": "calidad@polarizadosya.com", "name": "Sandra Calidad", "role": "calidad", "password": "calidad123"},
        {"email": "seguridad@polarizadosya.com", "name": "Jorge Jefe de Seguridad", "role": "seguridad", "password": "seguridad123"},
        {"email": "liquidaciones@polarizadosya.com", "name": "Laura Liquidaciones", "role": "liquidaciones", "password": "liquida123"},
    ]
    
    created = []
    for user_data in test_users:
        existing = await db.users.find_one({"email": user_data["email"]})
        if not existing:
            user_doc = {
                "id": str(uuid.uuid4()),
                "email": user_data["email"],
                "password": hash_password(user_data["password"]),
                "name": user_data["name"],
                "role": user_data["role"],
                "phone": None,
                "created_at": datetime.now(timezone.utc).isoformat()
            }
            await db.users.insert_one(user_doc)
            created.append({"email": user_data["email"], "role": user_data["role"], "password": user_data["password"]})
    
    return {"message": f"Created {len(created)} users", "users": created}

@api_router.post("/seed/bahias")
async def seed_bahias():
    """Create test bahias (garages/bays) for vehicle assignment"""
    _require_seed_enabled()
    bahias = [
        {"id": "bahia_1", "name": "Bahía 1", "description": "Polarizado Premium", "capacity": 1, "active": True},
        {"id": "bahia_2", "name": "Bahía 2", "description": "Polarizado Estándar", "capacity": 1, "active": True},
        {"id": "bahia_3", "name": "Bahía 3", "description": "PPF y Wrapping", "capacity": 1, "active": True},
        {"id": "bahia_4", "name": "Bahía 4", "description": "Ceramic Coating", "capacity": 1, "active": True},
        {"id": "bahia_5", "name": "Bahía 5", "description": "Detailing", "capacity": 1, "active": True},
        {"id": "bahia_6", "name": "Bahía 6", "description": "Multiservicio 1", "capacity": 1, "active": True},
        {"id": "bahia_7", "name": "Bahía 7", "description": "Multiservicio 2", "capacity": 1, "active": True},
        {"id": "bahia_8", "name": "Bahía 8", "description": "Reparaciones", "capacity": 1, "active": True},
        {"id": "bahia_9", "name": "Bahía 9", "description": "Express", "capacity": 1, "active": True},
        {"id": "bahia_10", "name": "Bahía 10", "description": "VIP", "capacity": 1, "active": True},
    ]
    
    created = []
    for bahia in bahias:
        existing = await db.bahias.find_one({"id": bahia["id"]})
        if not existing:
            bahia["created_at"] = datetime.now(timezone.utc).isoformat()
            bahia["current_order_id"] = None
            await db.bahias.insert_one(bahia)
            created.append(bahia["name"])
    
    return {"message": f"Created {len(created)} bahias", "bahias": created}

@api_router.get("/bahias")
async def get_bahias(current_user: dict = Depends(get_current_user)):
    """Get all bahias with their current status"""
    bahias = await db.bahias.find({}, {"_id": 0}).to_list(100)
    
    # Enrich with current order info
    for bahia in bahias:
        if bahia.get("current_order_id"):
            order = await db.orders.find_one({"id": bahia["current_order_id"]}, {"_id": 0})
            bahia["current_order"] = order
        else:
            bahia["current_order"] = None
    
    return bahias

@api_router.put("/bahias/{bahia_id}/assign")
async def assign_order_to_bahia(bahia_id: str, order_id: str, current_user: dict = Depends(require_roles([UserRole.ADMIN, UserRole.COORDINADOR]))):
    """Assign an order to a bahia"""
    bahia = await db.bahias.find_one({"id": bahia_id})
    if not bahia:
        raise HTTPException(status_code=404, detail="Bahía no encontrada")
    
    order = await db.orders.find_one({"id": order_id})
    if not order:
        raise HTTPException(status_code=404, detail="Orden no encontrada")
    
    # Update bahia
    await db.bahias.update_one(
        {"id": bahia_id},
        {"$set": {"current_order_id": order_id, "assigned_at": datetime.now(timezone.utc).isoformat()}}
    )
    
    # Update order with bahia info
    await db.orders.update_one(
        {"id": order_id},
        {"$set": {"bahia_id": bahia_id, "bahia_name": bahia["name"]}}
    )
    
    return {"message": f"Orden asignada a {bahia['name']}", "bahia_id": bahia_id, "order_id": order_id}

class BahiaReleaseRequest(BaseModel):
    completed: bool  # True = servicio terminado, False = falta algo
    completion_pin: Optional[str] = None  # required if completed=True
    notes: Optional[str] = None
    completion_photos: Optional[List[str]] = None  # base64 data URLs, max 10


@api_router.put("/bahias/{bahia_id}/release")
async def release_bahia(
    bahia_id: str,
    payload: BahiaReleaseRequest,
    current_user: dict = Depends(require_roles([UserRole.ADMIN, UserRole.COORDINADOR]))
):
    """Release a bahia. If completed=True, validates PIN, attaches notes+photos
    and moves the order to 'servicio_completado' for billing.
    If completed=False, just releases the bahia (order stays assigned, awaiting another bahia)."""
    
    bahia = await db.bahias.find_one({"id": bahia_id}, {"_id": 0})
    if not bahia:
        raise HTTPException(status_code=404, detail="Bahía no encontrada")
    
    current_order_id = bahia.get("current_order_id")
    
    if payload.completed:
        # Require PIN
        await _check_own_pin(current_user["id"], payload.completion_pin, "completar el servicio")
        
        # Limit photos
        photos = payload.completion_photos or []
        if len(photos) > 10:
            photos = photos[:10]
        
        # Update order if attached
        if current_order_id:
            current_order_for_postventa = await db.orders.find_one({"id": current_order_id}, {"_id": 0})
            is_postventa = bool(current_order_for_postventa.get("is_postventa")) if current_order_for_postventa else False
            target_status = OrderStatus.ENTREGADO.value if is_postventa else OrderStatus.EN_CALIDAD.value
            
            set_fields = {
                **({} if is_postventa else _quality_entry_fields(datetime.now(timezone.utc).isoformat())),
                "status": target_status,
                "service_completed_at": datetime.now(timezone.utc).isoformat(),
                "service_completion_notes": payload.notes,
                "service_completion_photos": photos,
                "released_by_coordinator_id": current_user["id"],
                "updated_at": datetime.now(timezone.utc).isoformat(),
            }
            if is_postventa:
                set_fields["delivered_at"] = datetime.now(timezone.utc).isoformat()
                set_fields["ready_for_delivery"] = True
            
            await db.orders.update_one({"id": current_order_id}, {"$set": set_fields})
            # Get order for history & email
            order = await db.orders.find_one({"id": current_order_id}, {"_id": 0})
            
            # Log history
            try:
                await log_order_history(
                    current_order_id, "SERVICIO_COMPLETADO_LIBERAR_BAHIA",
                    OrderStatus.EN_PROCESO.value, target_status,
                    current_user["id"], current_user["name"],
                    {"bahia_id": bahia_id, "photos_count": len(photos)}
                )
            except Exception:
                pass
            if not is_postventa:
                await _notify_quality(order)
            
            # Best-effort email to client + coordinators (compressed)
            if photos and RESEND_API_KEY and order.get("client_email"):
                try:
                    def _compress_all():
                        out = []
                        for idx, p in enumerate(photos):
                            data = _compress_data_url_image(p, max_dim=1280, quality=70)
                            if data:
                                out.append({"filename": f"servicio_{idx+1:02d}.jpg", "content": data})
                        return out
                    attachments_raw = await asyncio.to_thread(_compress_all)
                    if attachments_raw:
                        resend_attachments = [
                            {"filename": a["filename"], "content": base64.b64encode(a["content"]).decode("ascii")}
                            for a in attachments_raw
                        ]
                        recipients = {order["client_email"]}
                        coord_users = await db.users.find({"role": UserRole.COORDINADOR.value}, {"_id": 0, "email": 1}).to_list(50)
                        for u in coord_users:
                            if u.get("email"):
                                recipients.add(u["email"])
                        html = f"""
<div style="font-family:Arial,sans-serif;max-width:600px;margin:0 auto;color:#222;">
  <div style="background:#1e1e32;color:#fff;padding:16px 20px;">
    <h2 style="margin:0;">Polarizados Manager — Servicio Completado</h2>
  </div>
  <div style="padding:20px;">
    <p>Hola,</p>
    <p>El servicio fue completado. Adjuntamos las fotos de evidencia final.</p>
    <p><b>Vehículo:</b> {order.get('plate')} — {order.get('brand','')} {order.get('model','')}<br>
       <b>Orden:</b> {order.get('order_code','')}<br>
       <b>Observaciones:</b> {payload.notes or '-'}</p>
    <p>El vehículo pasa a control de calidad antes de la entrega.</p>
  </div>
</div>
""".strip()
                        params = {
                            "from": SENDER_EMAIL,
                            "to": list(recipients),
                            "subject": f"Servicio Completado - {order.get('plate')} - {order.get('order_code','')}",
                            "html": html,
                            "attachments": resend_attachments,
                        }
                        await asyncio.to_thread(resend.Emails.send, params)
                except Exception as e:
                    logger.warning(f"Could not send completion email: {e}")
    else:
        # "Falta algo": order stays assigned (status keeps), only bahia gets freed
        if current_order_id:
            await db.orders.update_one(
                {"id": current_order_id},
                {"$set": {
                    "bahia_id": None,
                    "bahia_name": None,
                    "service_pending_notes": payload.notes,
                    "updated_at": datetime.now(timezone.utc).isoformat(),
                }}
            )
            try:
                order = await db.orders.find_one({"id": current_order_id}, {"_id": 0})
                await log_order_history(
                    current_order_id, "BAHIA_LIBERADA_SIN_COMPLETAR",
                    order.get("status",""), order.get("status",""),
                    current_user["id"], current_user["name"],
                    {"bahia_id": bahia_id, "notes": payload.notes}
                )
            except Exception:
                pass
    
    # Always free the bahia
    await db.bahias.update_one(
        {"id": bahia_id},
        {"$set": {"current_order_id": None, "assigned_at": None}}
    )
    
    return {
        "message": "Servicio completado" if payload.completed else "Bahía liberada (servicio pendiente)",
        "completed": payload.completed,
    }

# ==================== CUTTING MODULE ====================
# ==================== MEDIDAS DEL TÉCNICO (antes de completar corte) ====================
MEASURE_ZONES = ("panoramico", "trasero", "laterales_delanteros", "laterales_traseros", "sunroof")


class MeasureZone(BaseModel):
    aplica: bool = True
    medida_cm: Optional[float] = None  # medida lineal de material (cm)
    piezas: Optional[int] = None       # solo laterales: número de vidrios de ese lado


class WindowCutMeasure(BaseModel):
    windows: List[str]                  # 1 o 2 ventanas (WINDOW_LABELS)
    medida_cm: Optional[float] = None


class TechMeasurements(BaseModel):
    # Modelo de corte que eligió el técnico: 'estandar' | 'lados' (Corte A / Corte B) | 'ventanas' (vidrios independientes)
    cut_model: Optional[str] = "estandar"
    panoramico: Optional[MeasureZone] = None
    trasero: Optional[MeasureZone] = None
    laterales_delanteros: Optional[MeasureZone] = None  # vidrios de las puertas delanteras (piloto y copiloto)
    laterales_traseros: Optional[MeasureZone] = None    # vidrios de las puertas traseras y custodias
    laterales_derecho: Optional[MeasureZone] = None     # modelo 'lados': Corte A
    laterales_izquierdo: Optional[MeasureZone] = None   # modelo 'lados': Corte B
    sunroof: Optional[MeasureZone] = None
    ventanas: Optional[List[WindowCutMeasure]] = None   # modelo 'ventanas'
    notes: Optional[str] = None


# Zonas que mide el técnico en cada modelo de corte
TECH_MODEL_ZONES = {
    "estandar": MEASURE_ZONES,
    "lados": ("panoramico", "trasero", "laterales_derecho", "laterales_izquierdo", "sunroof"),
}


@api_router.put("/orders/{order_id}/tech-measurements")
async def save_tech_measurements(
    order_id: str,
    data: TechMeasurements,
    current_user: dict = Depends(require_roles([UserRole.ADMIN, UserRole.COORDINADOR, UserRole.TECNICO])),
):
    """El técnico instalador confirma las medidas que necesita por zona. Corte recibe la notificación
    y solo entonces puede completar el corte."""
    order = await db.orders.find_one({"id": order_id}, {"_id": 0})
    if not order:
        raise HTTPException(status_code=404, detail="Orden no encontrada")
    if current_user["role"] == UserRole.TECNICO.value and current_user["id"] not in _order_tech_ids(order):
        raise HTTPException(status_code=403, detail="Este vehículo no está asignado a ti")
    if order.get("status") != OrderStatus.EN_CORTE.value:
        raise HTTPException(status_code=400, detail="Las medidas se colocan cuando el vehículo está en Corte")
    if order.get("cutting_status") == "completado":
        raise HTTPException(status_code=400, detail="El corte ya se completó; no se pueden cambiar las medidas")

    model = data.cut_model or "estandar"
    if model not in CUT_MODELS:
        raise HTTPException(status_code=400, detail="Modelo de corte inválido")
    zones: Dict[str, Any] = {}
    if model == "ventanas":
        cuts, used = [], set()
        for i, c in enumerate(data.ventanas or [], 1):
            wins = [w for w in dict.fromkeys(c.windows or []) if w]
            if not 1 <= len(wins) <= 2 or any(w not in WINDOW_LABELS for w in wins):
                raise HTTPException(status_code=400, detail=f"Corte {i}: elige mínimo 1 y máximo 2 ventanas")
            if used & set(wins):
                raise HTTPException(status_code=400, detail="Una ventana no puede estar en dos cortes")
            used |= set(wins)
            if not c.medida_cm or c.medida_cm <= 0 or c.medida_cm > 1000:
                raise HTTPException(status_code=400, detail=f"Coloca la medida lineal del corte {i}")
            cuts.append({"windows": wins, "medida_cm": round(float(c.medida_cm), 1)})
        if not cuts:
            raise HTTPException(status_code=400, detail="Agrega al menos un corte con sus ventanas y medida")
        zones["ventanas"] = cuts
    else:
        for key in TECH_MODEL_ZONES[model]:
            z: Optional[MeasureZone] = getattr(data, key)
            if z is None:
                raise HTTPException(status_code=400, detail=f"Falta la medida de {_zone_label(key)}")
            if not z.aplica:
                zones[key] = {"aplica": False}
                continue
            if not z.medida_cm or z.medida_cm <= 0 or z.medida_cm > 1000:
                raise HTTPException(status_code=400, detail=f"Coloca la medida lineal de {_zone_label(key)}, o márcalo como No aplica")
            zone = {"aplica": True, "medida_cm": round(float(z.medida_cm), 1)}
            if key.startswith("laterales"):
                zone["piezas"] = max(1, int(z.piezas or 1))
            zones[key] = zone
        if not any(z["aplica"] for z in zones.values()):
            raise HTTPException(status_code=400, detail="Coloca las medidas de al menos una zona")

    now = datetime.now(timezone.utc).isoformat()
    first_time = not (order.get("tech_measurements") or {}).get("confirmed_at")
    record = {"cut_model": model, **zones, "notes": (data.notes or "").strip() or None, "confirmed_at": now,
              "confirmed_by_id": current_user["id"], "confirmed_by_name": current_user["name"]}
    await db.orders.update_one({"id": order_id}, {"$set": {"tech_measurements": record, "updated_at": now}})
    await log_order_history(
        order_id, "MEDIDAS_TECNICO", order["status"], order["status"],
        current_user["id"], current_user["name"], {"cut_model": model, "zones": zones, "notes": record["notes"]},
    )
    await create_alert(
        UserRole.CORTE.value, AlertType.MEDIDAS_TECNICO,
        "Medidas listas para corte" if first_time else "Medidas actualizadas",
        f"{order.get('plate')} · {current_user['name']} confirmó las medidas. Ya puedes completar el corte.",
        order_id,
    )
    return {"message": "Medidas confirmadas", "tech_measurements": record}


@api_router.get("/cutting/pending")
async def get_cutting_pending(current_user: dict = Depends(require_roles([UserRole.ADMIN, UserRole.CORTE, UserRole.COORDINADOR]))):
    """Get orders pending cutting (polarizado/PPF services after check-in)"""
    # Services that require cutting
    cutting_services = [
        "nanooptik", "black_ceramic_autobahn", "ultraoptik_aswf", 
        "ceramic_i3_autobahn", "ceramic_i3_plus_autobahn", "huperoptik",
        "ultrasecure", "ppf_matte", "ppf_brillante", "matte", "brillante",
        "proteccion_ppf", "wrap", "polarizado", "3m", "crystalline", "mixto"
    ]
    
    # Corte recibe los vehículos cuando ya tienen técnicos asignados (estado en_corte)
    orders = await db.orders.find(
        {"status": "en_corte"},
        {"_id": 0}
    ).to_list(100)
    
    # Filter orders that have cutting services
    cutting_orders = []
    for order in orders:
        services = order.get("services", [])
        has_cutting_service = False
        cutting_service_names = []
        
        for svc in services:
            svc_id = (svc.get("service") or "").lower().replace(" ", "_")
            svc_desc = (svc.get("description") or "").lower()
            
            # Check if this service requires cutting
            if any(cs in svc_id or cs in svc_desc for cs in cutting_services) or \
               "polarizado" in svc_desc or "ppf" in svc_desc or "ultrasecure" in svc_desc:
                has_cutting_service = True
                cutting_service_names.append({
                    "name": svc.get("description") or svc.get("service") or "Servicio",
                    "service": svc.get("service"),
                    "film_label": svc.get("film_label"),
                    "parts": svc.get("parts", []),
                    "part_percentages": svc.get("part_percentages") or {},
                    "ppf_scope": svc.get("ppf_scope"),
                    "ppf_parts": svc.get("ppf_parts") or [],
                    "ppf_finish": svc.get("ppf_finish"),
                    "ppf_color": svc.get("ppf_color"),
                    "price": svc.get("price", 0)
                })
        
        if has_cutting_service:
            order["cutting_services"] = cutting_service_names
            order["ppf_plan"] = _order_ppf_plan(order)
            order["cutting_status"] = order.get("cutting_status", "pendiente")
            cutting_orders.append(order)
    
    return cutting_orders

@api_router.put("/cutting/{order_id}/start")
async def start_cutting(order_id: str, current_user: dict = Depends(require_roles([UserRole.ADMIN, UserRole.CORTE]))):
    """Mark cutting as started for an order. Must be in en_revision status (after 360 inspection)."""
    order = await db.orders.find_one({"id": order_id})
    if not order:
        raise HTTPException(status_code=404, detail="Orden no encontrada")
    if order.get("status") != "en_corte" or not order.get("assigned_technician_id"):
        raise HTTPException(
            status_code=400,
            detail="Esta orden no tiene técnicos asignados. Asígnalos primero en 'Autos por Asignar'."
        )
    
    await db.orders.update_one(
        {"id": order_id},
        {"$set": {
            "status": "en_corte",
            "cutting_status": "en_proceso",
            "cutting_started_at": datetime.now(timezone.utc).isoformat(),
            "cutting_started_by": current_user["id"]
        }}
    )
    
    # Add to history
    await db.order_history.insert_one({
        "id": str(uuid.uuid4()),
        "order_id": order_id,
        "action": "cutting_started",
        "status": "en_corte",
        "user_id": current_user["id"],
        "user_name": current_user.get("name", current_user["email"]),
        "created_at": datetime.now(timezone.utc).isoformat()
    })
    
    return {"message": "Corte iniciado", "status": "en_corte"}

class CuttingCompleteRequest(BaseModel):
    measurements: Optional[str] = None  # legacy free-text
    notes: Optional[str] = None
    part_measurements: Optional[Dict[str, str]] = None  # {part_id: "120x60 cm"}
    ppf_vehicle_serial: Optional[str] = None
    ppf_vehicle_model: Optional[str] = None
    inventory_item_id: Optional[str] = None  # rollo utilizado para descuento automático (modo agregado)
    meters_used: Optional[float] = None  # override manual (si no, se calcula desde part_measurements)
    # Descuento granular: por pieza, qué rollo usar
    # {part_id: {"tipo_rollo": "spectra", "inventory_item_id": "INV-001", "is_aprovechamiento": bool}}
    part_materials: Optional[Dict[str, Dict[str, Any]]] = None
    # Cortes por zona de las medidas del técnico: {zona: [{material, inventory_item_id, metros, reutilizable}]}
    zone_cuts: Optional[Dict[str, List["ZoneCutLine"]]] = None
    # El cortador confirmó el corte extradimensional (el rollo queda en negativo y se da de baja)
    confirm_extra_cut: bool = False
    # Modelo de corte: 'estandar' (zonas del técnico), 'lados' (Corte A lado derecho / Corte B lado izquierdo)
    # o 'ventanas' (vidrios independientes: 1 o 2 ventanas por corte)
    cut_model: Optional[str] = None


class ZoneCutLine(BaseModel):
    material: str
    inventory_item_id: Optional[str] = None  # rollo del que sale el corte
    metros: float
    reutilizable: bool = False  # material reutilizable: no descuenta del rollo
    reusable_piece_id: Optional[str] = None  # pieza reutilizable registrada de la que sale el corte
    layer: Optional[str] = None  # Ultrasecure: 'polarizado' = capa de polarizado que incluye el servicio


CuttingCompleteRequest.model_rebuild()

# (máx. materiales, máx. rollos) por zona
ZONE_CUT_LIMITS = {
    "panoramico": (1, 1),
    "trasero": (1, 1),
    "laterales_delanteros": (3, 2),
    "laterales_traseros": (3, 2),
    # Zonas anteriores (medidas tomadas antes del cambio a delanteros/traseros)
    "laterales_izquierdo": (3, 2),
    "laterales_derecho": (3, 2),
    "sunroof": (1, 1),
}
ZONE_LABELS = {
    "panoramico": "Panorámico", "trasero": "Trasero / Luneta", "laterales_delanteros": "Laterales delanteros",
    "laterales_traseros": "Laterales traseros", "sunroof": "Sunroof",
    "laterales_izquierdo": "Corte B · lado izquierdo", "laterales_derecho": "Corte A · lado derecho",
}
# Modelos de corte y las zonas de vidrio que admite cada uno
CUT_MODELS = {
    "estandar": {"panoramico", "trasero", "laterales_delanteros", "laterales_traseros", "sunroof",
                 "laterales_izquierdo", "laterales_derecho"},
    "lados": {"panoramico", "trasero", "laterales_derecho", "laterales_izquierdo", "sunroof"},
    "ventanas": set(),  # solo "ventanas:<v1>[,<v2>]"
}
# Modelo 3: vidrios independientes; cada corte lleva 1 o 2 ventanas
WINDOW_LABELS = {
    "panoramico": "Panorámico", "luneta": "Luneta", "delantera_der": "Delantera derecha", "delantera_izq": "Delantera izquierda",
    "trasera_der": "Trasera derecha", "trasera_izq": "Trasera izquierda", "custodia_der": "Custodia derecha",
    "custodia_izq": "Custodia izquierda", "sunroof": "Sunroof",
}
WINDOWS_ZONE_PREFIX = "ventanas:"


def _zone_windows(zone: str) -> List[str]:
    return [w for w in zone[len(WINDOWS_ZONE_PREFIX):].split(",") if w] if zone.startswith(WINDOWS_ZONE_PREFIX) else []


# PPF: "ppf_full" = un corte aproximado para todo el carro; "ppf:<parte>" = corte lineal de cada parte comprada
PPF_FULL_ZONE = "ppf_full"


def _is_ppf_zone(zone: str) -> bool:
    return zone == PPF_FULL_ZONE or zone.startswith("ppf:")


def _zone_label(zone: str) -> str:
    if zone == PPF_FULL_ZONE:
        return "PPF full (corte aproximado)"
    if zone.startswith("ppf:"):
        return f"PPF · {zone[4:]}"
    if zone.startswith(WINDOWS_ZONE_PREFIX):
        return "Ventana" + ("s" if len(_zone_windows(zone)) > 1 else "") + ": " + \
            " + ".join(WINDOW_LABELS.get(w, w) for w in _zone_windows(zone))
    return ZONE_LABELS.get(zone, zone)


def _order_ppf_plan(order: dict) -> Optional[dict]:
    """Qué PPF compró el cliente: {"scope": "full"} o {"scope": "partes", "parts": [...]}; None si no hay PPF."""
    parts, full = [], False
    for svc in order.get("services") or []:
        sid = (svc.get("service") or "").lower()
        scope = svc.get("ppf_scope") or ("full" if sid == "ppf_full_body" else "partes" if sid == "ppf_partes" else None)
        if scope == "full":
            full = True
        elif scope == "partes":
            parts += [p for p in (svc.get("ppf_parts") or []) if p and p not in parts]
    if full:
        return {"scope": "full", "parts": []}
    if parts:
        return {"scope": "partes", "parts": parts}
    return None


POLARIZADO_REFS = {it for g in CUTTING_REFERENCE_GROUPS if g.get("categoria") == "polarizado" for it in g["items"]}


def _order_is_ultrasecure(order: dict) -> bool:
    return any("micras" in (s.get("service") or "").lower() or "ultrasecure" in (s.get("description") or "").lower()
               for s in order.get("services") or [] if isinstance(s, dict))


async def _plan_zone_cuts(zone_cuts: Dict[str, List[ZoneCutLine]], cut_model: Optional[str] = None,
                          ultrasecure: bool = False) -> Dict[str, Any]:
    """Valida los cortes por zona (límites de materiales/rollos y stock) antes de descontar nada.
    Ultrasecure: cada vidrio lleva la película de seguridad y además la capa de polarizado que incluye el servicio."""
    lines = []
    per_roll: Dict[str, float] = {}
    model = cut_model or "estandar"
    if model not in CUT_MODELS:
        raise HTTPException(status_code=400, detail="Modelo de corte inválido")
    used_windows: set = set()
    for zone, zlines in (zone_cuts or {}).items():
        if not _is_ppf_zone(zone):
            if model == "ventanas":
                wins = _zone_windows(zone)
                if not 1 <= len(wins) <= 2 or len(set(wins)) != len(wins) or any(w not in WINDOW_LABELS for w in wins):
                    raise HTTPException(status_code=400, detail="Cada corte de vidrios independientes lleva mínimo 1 y máximo 2 ventanas")
                if used_windows & set(wins):
                    raise HTTPException(status_code=400, detail="Una ventana no puede estar en dos cortes")
                used_windows |= set(wins)
            elif zone not in CUT_MODELS[model]:
                raise HTTPException(status_code=400, detail=f"La zona {_zone_label(zone)} no corresponde al modelo de corte elegido")
        if _is_ppf_zone(zone) or zone.startswith(WINDOWS_ZONE_PREFIX):
            max_mat, max_rolls = (1, 1)
        elif zone in ZONE_CUT_LIMITS:
            max_mat, max_rolls = ZONE_CUT_LIMITS[zone]
        else:
            raise HTTPException(status_code=400, detail=f"Zona desconocida: {zone}")
        label = _zone_label(zone)
        if ultrasecure and not _is_ppf_zone(zone):
            max_mat, max_rolls = max_mat + 1, max_rolls + 1
            pol = [ln for ln in zlines if ln.layer == "polarizado"]
            if not pol:
                raise HTTPException(status_code=400, detail=f"{label}: el Ultrasecure incluye polarizado; registra el polarizado que se coloca")
            if len(pol) == len(zlines):
                raise HTTPException(status_code=400, detail=f"{label}: registra también la película de seguridad")
            bad = next((ln.material for ln in pol if (ln.material or "").strip() and ln.material.strip() not in POLARIZADO_REFS), None)
            if bad:
                raise HTTPException(status_code=400, detail=f"{label}: {bad} no es un polarizado")
        if len(zlines) > max_mat:
            raise HTTPException(status_code=400, detail=f"{label} admite máximo {max_mat} material(es)")
        rolls = {ln.inventory_item_id for ln in zlines if ln.inventory_item_id and not ln.reutilizable}
        if len(rolls) > max_rolls:
            raise HTTPException(status_code=400, detail=f"{label} admite máximo {max_rolls} rollo(s)")
        for ln in zlines:
            if not (ln.material or "").strip():
                raise HTTPException(status_code=400, detail=f"Elige el material de {label}")
            if not ln.metros or ln.metros <= 0 or ln.metros > 60:
                raise HTTPException(status_code=400, detail=f"Metros inválidos en {label}")
            if ln.reusable_piece_id:
                ln.reutilizable = True
            if not ln.reutilizable and not ln.inventory_item_id:
                raise HTTPException(status_code=400, detail=f"Elige el rollo de {label} o márcalo como reutilizable")
            if not ln.reutilizable:
                per_roll[ln.inventory_item_id] = round(per_roll.get(ln.inventory_item_id, 0) + ln.metros, 2)
            lines.append({"zone": zone, "zone_label": _zone_label(zone), "material": ln.material.strip(), "inventory_item_id": ln.inventory_item_id,
                          "metros": round(ln.metros, 2), "reutilizable": bool(ln.reutilizable),
                          "reusable_piece_id": ln.reusable_piece_id, "layer": ln.layer})
    if not lines:
        raise HTTPException(status_code=400, detail="Registra al menos un corte")
    piece_ids = [ln["reusable_piece_id"] for ln in lines if ln["reusable_piece_id"]]
    if len(piece_ids) != len(set(piece_ids)):
        raise HTTPException(status_code=400, detail="Una pieza reutilizable solo se puede usar en un corte")
    pieces = {p["id"]: p for p in await db.reusable_pieces.find(
        {"id": {"$in": piece_ids}, "status": "disponible"}, {"_id": 0}).to_list(50)} if piece_ids else {}
    for ln in lines:
        if ln["reusable_piece_id"]:
            piece = pieces.get(ln["reusable_piece_id"])
            if not piece:
                raise HTTPException(status_code=400, detail="La pieza reutilizable elegida ya no está disponible")
            ln["reusable_piece_codigo"] = piece["codigo"]
    rolls_info = {}
    for inv_id, meters in per_roll.items():
        roll = await db.inventory.find_one({"id": inv_id, "active": True}, {"_id": 0})
        if not roll or roll.get("tipo_articulo") != "rollo":
            raise HTTPException(status_code=400, detail="Rollo no válido")
        if roll.get("en_stock_corte") is False:
            raise HTTPException(status_code=400,
                                detail=f"El rollo {roll.get('codigo')} está en bodega: muévelo al stock de corte desde Inventario")
        _check_roll_cut(roll, meters)
        rolls_info[inv_id] = roll
    for ln in lines:
        roll = rolls_info.get(ln["inventory_item_id"]) if not ln["reutilizable"] else None
        ln["rollo_codigo"] = roll.get("codigo") if roll else None
        ln["rollo_nombre"] = roll.get("nombre") if roll else None
    summary = "; ".join(
        f"{_zone_label(ln['zone'])}{' (polarizado)' if ln.get('layer') == 'polarizado' else ''}: {ln['metros']} m {ln['material']}"
        + ((f" (pieza reutilizable {ln['reusable_piece_codigo']})" if ln.get("reusable_piece_codigo") else " (reutilizable)")
           if ln["reutilizable"] else f" · {ln['rollo_codigo']}")
        for ln in lines
    )
    return {"lines": lines, "per_roll": per_roll, "summary": summary}


# Cortes de PPF adicionales: durante todo el servicio (desde el ingreso hasta antes de la entrega)
EXTRA_PPF_CUT_CLOSED = {OrderStatus.AGENDADO.value, OrderStatus.ENTREGADO.value, OrderStatus.DESISTIMIENTO.value}


class ExtraPpfCutLine(BaseModel):
    part: str  # parte del vehículo (Capot, Bomper…) o "Full Body"
    zone: Optional[str] = None  # corte principal: zona del corte (ppf_full o ppf:<parte>)
    material: str
    inventory_item_id: Optional[str] = None
    metros: float
    reutilizable: bool = False
    reusable_piece_id: Optional[str] = None


class ExtraPpfCutRequest(BaseModel):
    pin: Optional[str] = None  # PIN de coordinador (sin PIN el corte va a la cola de aprobación)
    reason: str  # por qué se necesita (pieza dañada, parte adicional…)
    lines: List[ExtraPpfCutLine]
    confirm_extra_cut: bool = False


def _ppf_order_summary(o: dict) -> dict:
    return {k: o.get(k) for k in ("id", "order_code", "plate", "brand", "model", "client_name", "status",
                                  "cutting_status", "assigned_technicians", "extra_ppf_cuts")} | {"ppf_plan": _order_ppf_plan(o)}


@api_router.get("/cutting/ppf-in-service")
async def list_ppf_in_service(current_user: dict = Depends(require_roles([UserRole.ADMIN, UserRole.CORTE, UserRole.COORDINADOR]))):
    """Vehículos con PPF en servicio (ingresados y aún no entregados): se les puede agregar un corte de PPF."""
    orders = await db.orders.find({"status": {"$nin": list(EXTRA_PPF_CUT_CLOSED)}}, {"_id": 0}).sort("ingreso_at", -1).to_list(300)
    return [_ppf_order_summary(o) for o in orders if _order_ppf_plan(o)]


async def _validate_ppf_lines(lines_in: List["ExtraPpfCutLine"], confirm_extra_cut: bool):
    """Valida las líneas de un corte de PPF (parte, material, metros, rollo o pieza reutilizable) y el stock."""
    per_roll, lines = {}, []
    for ln in lines_in:
        part, material = (ln.part or "").strip(), (ln.material or "").strip()
        if not part or not material:
            raise HTTPException(status_code=400, detail="Cada corte necesita la parte y el material")
        if not ln.metros or ln.metros <= 0 or ln.metros > 60:
            raise HTTPException(status_code=400, detail=f"Metros inválidos en {part}")
        reusable = bool(ln.reutilizable or ln.reusable_piece_id)
        if not reusable:
            if not ln.inventory_item_id:
                raise HTTPException(status_code=400, detail=f"Elige el rollo de {part} o márcalo como reutilizable")
            per_roll[ln.inventory_item_id] = round(per_roll.get(ln.inventory_item_id, 0) + ln.metros, 2)
        lines.append({"part": part, "zone": ln.zone, "material": material, "metros": round(ln.metros, 2), "reutilizable": reusable,
                      "inventory_item_id": None if reusable else ln.inventory_item_id,
                      "reusable_piece_id": ln.reusable_piece_id})
    if not lines:
        raise HTTPException(status_code=400, detail="Registra al menos un corte")
    piece_ids = [ln["reusable_piece_id"] for ln in lines if ln["reusable_piece_id"]]
    pieces = {p["id"]: p for p in await db.reusable_pieces.find(
        {"id": {"$in": piece_ids}, "status": "disponible"}, {"_id": 0}).to_list(50)} if piece_ids else {}
    if len(pieces) != len(set(piece_ids)) or len(piece_ids) != len(set(piece_ids)):
        raise HTTPException(status_code=400, detail="Una pieza reutilizable elegida ya no está disponible")
    rolls = {}
    for inv_id, meters in per_roll.items():
        roll = await db.inventory.find_one({"id": inv_id, "active": True}, {"_id": 0})
        if not roll or roll.get("tipo_articulo") != "rollo":
            raise HTTPException(status_code=400, detail="Rollo no válido")
        if roll.get("en_stock_corte") is False:
            raise HTTPException(status_code=400, detail=f"El rollo {roll.get('codigo')} está en bodega: muévelo al stock de corte")
        if _check_roll_cut(roll, meters) and not confirm_extra_cut:
            raise HTTPException(status_code=400, detail=(
                f"El rollo {roll.get('codigo')} solo tiene {roll.get('metros_restantes') or 0} m: confirma el corte "
                "extradimensional (el rollo quedará en negativo y se dará de baja)"))
        rolls[inv_id] = roll
    return lines, per_roll, rolls, pieces


async def _execute_extra_ppf_cut(order: dict, plan, reason: str, user: dict, approved_with: str,
                                 approved_by_name: Optional[str] = None) -> dict:
    """Descuenta los rollos de un corte de PPF adicional ya aprobado y lo registra en la orden."""
    lines, per_roll, rolls, pieces = plan
    order_id = order["id"]
    now = datetime.now(timezone.utc).isoformat()
    results = []
    for inv_id, meters in per_roll.items():
        roll = rolls[inv_id]
        res = await _consume_roll(roll, meters, user, {
            "type": "deduct_extra_ppf_cut", "order_id": order_id,
            "reason": f"Corte PPF adicional - Orden {order.get('order_code', '')}: {reason}"}, order)
        results.append({"item_id": inv_id, "rollo_codigo": roll.get("codigo"), "rollo_nombre": roll.get("nombre"),
                        "meters_used": meters, "new_remaining": res["new_remaining"],
                        "extra_cut": res["extra_cut"], "dado_de_baja": res["retired"]})
        for ln in lines:
            if ln["inventory_item_id"] == inv_id:
                ln["rollo_codigo"] = roll.get("codigo")
    for ln in lines:
        if ln["reusable_piece_id"]:
            p = pieces[ln["reusable_piece_id"]]
            ln["reusable_piece_codigo"] = p["codigo"]
            await db.reusable_pieces.update_one({"id": p["id"], "status": "disponible"}, {"$set": {
                "status": "usada", "used_at": now, "used_by_name": user.get("name"), "used_order_id": order_id,
                "used_order_code": order.get("order_code"), "used_plate": order.get("plate"),
                "used_zone": f"PPF adicional: {ln['part']}", "used_metros": ln["metros"]}})
    entry = {"id": str(uuid.uuid4()), "lines": lines, "reason": reason, "total_metros": round(sum(l["metros"] for l in lines), 2),
             "order_status": order.get("status"), "approved_with": approved_with, "approved_by_name": approved_by_name,
             "created_by_id": user["id"], "created_by_name": user.get("name"), "created_at": now}
    await db.orders.update_one({"id": order_id}, {"$push": {"extra_ppf_cuts": entry}, "$set": {"updated_at": now}})
    await log_order_history(order_id, "CORTE_PPF_ADICIONAL", order.get("status"), order.get("status"),
                            user["id"], user.get("name"),
                            {"reason": reason, "approved_with": approved_with,
                             "lines": [f"{l['part']}: {l['metros']} m {l['material']}" for l in lines]})
    return {"cut": entry, "inventory_deduction": results}


@api_router.post("/cutting/{order_id}/extra-ppf-cut")
async def add_extra_ppf_cut(order_id: str, data: ExtraPpfCutRequest,
                            current_user: dict = Depends(require_roles([UserRole.ADMIN, UserRole.CORTE, UserRole.COORDINADOR]))):
    """Corte de PPF adicional en cualquier momento del servicio. Con el PIN de coordinador se aprueba y descuenta
    al momento; sin PIN queda en la cola de aprobación del coordinador."""
    order = await db.orders.find_one({"id": order_id}, {"_id": 0})
    if not order:
        raise HTTPException(status_code=404, detail="Orden no encontrada")
    if order.get("status") in EXTRA_PPF_CUT_CLOSED:
        raise HTTPException(status_code=400, detail="Solo se agregan cortes a vehículos en servicio (ingresados y sin entregar)")
    if not _order_ppf_plan(order):
        raise HTTPException(status_code=400, detail="Esta orden no tiene servicio de PPF")
    reason = (data.reason or "").strip()
    if len(reason) < 3:
        raise HTTPException(status_code=400, detail="Escribe el motivo del corte adicional")
    plan = await _validate_ppf_lines(data.lines, data.confirm_extra_cut)
    if not (data.pin or "").strip():
        req = await _create_ppf_request(order, "adicional", plan[0], reason, data.confirm_extra_cut, current_user)
        return {"message": "Corte adicional enviado a aprobación del coordinador", "request": req, "queued": True}
    approver = await _reschedule_authorizer(data.pin, current_user["id"], [UserRole.COORDINADOR.value, UserRole.ADMIN.value],
                                            "de un coordinador")
    res = await _execute_extra_ppf_cut(order, plan, reason, current_user, "pin_coordinador")
    summary = "; ".join(f"{l['part']} {l['metros']} m" for l in plan[0])
    await create_alert("coordinador", AlertType.CORTE_PPF_ADICIONAL, f"Corte PPF adicional · {order.get('plate')}",
                       f"{current_user.get('name')} registró con el PIN de {approver['name']}: {summary}. Motivo: {reason}", order_id)
    return {"message": "Corte adicional de PPF registrado", **res}


# ==================== COLA DE APROBACIÓN DE CORTES PPF ====================
# Todo corte de PPF lo aprueba un coordinador antes de cortar: el principal (Completar corte) y los adicionales.
class PpfApprovalRequest(BaseModel):
    lines: List["ExtraPpfCutLine"]
    confirm_extra_cut: bool = False


class PpfReview(BaseModel):
    action: str  # 'aprobar' | 'rechazar'
    note: Optional[str] = None


async def _create_ppf_request(order: dict, kind: str, lines: List[dict], reason: Optional[str], confirm_extra_cut: bool,
                              user: dict) -> dict:
    now = datetime.now(timezone.utc).isoformat()
    if kind == "principal":
        # Un solo pedido pendiente por orden: si corte lo vuelve a enviar, se reemplaza
        await db.ppf_cut_requests.delete_many({"order_id": order["id"], "kind": "principal", "status": "pendiente"})
    req = {"id": str(uuid.uuid4()), "order_id": order["id"], "order_code": order.get("order_code"), "plate": order.get("plate"),
           "brand": order.get("brand"), "model": order.get("model"), "client_name": order.get("client_name"),
           "ppf_plan": _order_ppf_plan(order), "kind": kind, "lines": lines, "reason": reason,
           "total_metros": round(sum(l["metros"] for l in lines), 2), "confirm_extra_cut": bool(confirm_extra_cut),
           "status": "pendiente", "requested_by_id": user["id"], "requested_by_name": user.get("name"), "created_at": now}
    await db.ppf_cut_requests.insert_one(dict(req))
    if kind == "principal":
        await db.orders.update_one({"id": order["id"]}, {"$set": {"ppf_approval": {
            "status": "pendiente", "request_id": req["id"], "requested_by_name": user.get("name"), "requested_at": now}}})
    summary = "; ".join(f"{l['part']} {l['metros']} m {l['material']}" for l in lines)
    await create_alert("coordinador", AlertType.CORTE_PPF_ADICIONAL,
                       f"Corte PPF por aprobar · {order.get('plate')}" + (" (adicional)" if kind == "adicional" else ""),
                       f"{user.get('name')} pide aprobar: {summary}" + (f". Motivo: {reason}" if reason else "")
                       + ". Apruébalo en Aprobación de cortes.", order["id"])
    return req


@api_router.post("/cutting/{order_id}/ppf-approval")
async def request_ppf_approval(order_id: str, data: PpfApprovalRequest,
                               current_user: dict = Depends(require_roles([UserRole.ADMIN, UserRole.CORTE, UserRole.COORDINADOR]))):
    """Corte envía el corte principal de PPF (material, rollo y metros de cada parte) a aprobación del coordinador."""
    order = await db.orders.find_one({"id": order_id}, {"_id": 0})
    if not order:
        raise HTTPException(status_code=404, detail="Orden no encontrada")
    if order.get("status") != OrderStatus.EN_CORTE.value or order.get("cutting_status") == "completado":
        raise HTTPException(status_code=400, detail="El vehículo no está pendiente de corte")
    if not _order_ppf_plan(order):
        raise HTTPException(status_code=400, detail="Esta orden no tiene servicio de PPF")
    if (order.get("ppf_approval") or {}).get("status") == "aprobado":
        raise HTTPException(status_code=400, detail="El corte de PPF ya está aprobado")
    lines, *_ = await _validate_ppf_lines(data.lines, data.confirm_extra_cut)
    req = await _create_ppf_request(order, "principal", lines, None, data.confirm_extra_cut, current_user)
    return {"message": "Corte de PPF enviado a aprobación del coordinador", "request": req,
            "ppf_approval": {"status": "pendiente", "request_id": req["id"], "requested_by_name": current_user.get("name")}}


@api_router.get("/cutting/ppf-requests")
async def list_ppf_requests(status: str = "pendiente",
                            current_user: dict = Depends(require_roles([UserRole.ADMIN, UserRole.CORTE, UserRole.COORDINADOR]))):
    query: Dict[str, Any] = {} if status == "todas" else {"status": status}
    return await db.ppf_cut_requests.find(query, {"_id": 0}).sort("created_at", -1).to_list(200)


@api_router.put("/cutting/ppf-requests/{request_id}/review")
async def review_ppf_request(request_id: str, data: PpfReview,
                             current_user: dict = Depends(require_roles([UserRole.ADMIN, UserRole.COORDINADOR]))):
    """El coordinador aprueba o rechaza un corte de PPF. Un adicional aprobado se descuenta del inventario al momento;
    el principal queda aprobado para que corte lo confirme en Completar corte."""
    req = await db.ppf_cut_requests.find_one({"id": request_id}, {"_id": 0})
    if not req:
        raise HTTPException(status_code=404, detail="Solicitud no encontrada")
    if req["status"] != "pendiente":
        raise HTTPException(status_code=400, detail="Esta solicitud ya fue revisada")
    if data.action not in ("aprobar", "rechazar"):
        raise HTTPException(status_code=400, detail="Acción inválida")
    note = (data.note or "").strip() or None
    if data.action == "rechazar" and not note:
        raise HTTPException(status_code=400, detail="Escribe por qué se rechaza")
    order = await db.orders.find_one({"id": req["order_id"]}, {"_id": 0})
    if not order:
        raise HTTPException(status_code=404, detail="Orden no encontrada")
    now = datetime.now(timezone.utc).isoformat()
    review = {"reviewed_by_id": current_user["id"], "reviewed_by_name": current_user.get("name"), "reviewed_at": now,
              "review_note": note}
    result: Dict[str, Any] = {}
    if data.action == "rechazar":
        new_status = "rechazado"
    elif req["kind"] == "adicional":
        if order.get("status") in EXTRA_PPF_CUT_CLOSED:
            raise HTTPException(status_code=400, detail="El vehículo ya no está en servicio")
        line_models = [ExtraPpfCutLine(**{k: l.get(k) for k in ("part", "zone", "material", "inventory_item_id", "metros",
                                                                "reutilizable", "reusable_piece_id")}) for l in req["lines"]]
        plan = await _validate_ppf_lines(line_models, req.get("confirm_extra_cut"))
        requester = await db.users.find_one({"id": req["requested_by_id"]}, {"_id": 0}) or current_user
        result = await _execute_extra_ppf_cut(order, plan, req.get("reason") or "", requester, "cola_coordinador",
                                              current_user.get("name"))
        new_status = "ejecutado"
    else:
        new_status = "aprobado"
    await db.ppf_cut_requests.update_one({"id": request_id}, {"$set": {"status": new_status, **review}})
    if req["kind"] == "principal":
        await db.orders.update_one({"id": order["id"]}, {"$set": {"ppf_approval": {
            "status": "aprobado" if new_status == "aprobado" else "rechazado", "request_id": request_id,
            "lines": req["lines"] if new_status == "aprobado" else None,
            "requested_by_name": req.get("requested_by_name"), **review}}})
    verdict = {"aprobado": "aprobado: ya puedes cortarlo", "ejecutado": "aprobado y descontado del inventario",
               "rechazado": f"rechazado: {note}"}[new_status]
    await db.alerts.insert_one({"id": str(uuid.uuid4()), "recipient_id": req["requested_by_id"],
                                "alert_type": AlertType.CORTE_PPF_ADICIONAL.value,
                                "title": f"Corte PPF {'adicional ' if req['kind'] == 'adicional' else ''}{req.get('plate')} {new_status}",
                                "message": f"{current_user.get('name')} lo revisó: {verdict}.", "order_id": order["id"],
                                "read": False, "created_at": now})
    return {"message": f"Corte de PPF {new_status}", "status": new_status, **result}


class CuttingDraft(BaseModel):
    data: Dict[str, Any]  # estado del formulario de Completar corte (modelo, cortes, notas…)


@api_router.put("/cutting/{order_id}/draft")
async def save_cutting_draft(order_id: str, payload: CuttingDraft,
                             current_user: dict = Depends(require_roles([UserRole.ADMIN, UserRole.CORTE]))):
    """Guarda el corte a medio llenar para retomarlo sin volver a diligenciar."""
    if len(json.dumps(payload.data, default=str)) > 200_000:
        raise HTTPException(status_code=400, detail="El borrador es demasiado grande")
    order = await db.orders.find_one({"id": order_id}, {"_id": 0, "status": 1, "cutting_status": 1})
    if not order:
        raise HTTPException(status_code=404, detail="Orden no encontrada")
    if order.get("status") != OrderStatus.EN_CORTE.value or order.get("cutting_status") == "completado":
        raise HTTPException(status_code=400, detail="Este vehículo ya no está pendiente de corte")
    draft = {"data": payload.data, "saved_at": datetime.now(timezone.utc).isoformat(),
             "saved_by_name": current_user.get("name")}
    await db.orders.update_one({"id": order_id}, {"$set": {"cutting_draft": draft}})
    return {"message": "Borrador del corte guardado", "cutting_draft": draft}


@api_router.delete("/cutting/{order_id}/draft")
async def delete_cutting_draft(order_id: str, current_user: dict = Depends(require_roles([UserRole.ADMIN, UserRole.CORTE]))):
    await db.orders.update_one({"id": order_id}, {"$set": {"cutting_draft": None}})
    return {"message": "Borrador descartado"}


@api_router.put("/cutting/{order_id}/complete")
async def complete_cutting(
    order_id: str,
    payload: Optional[CuttingCompleteRequest] = None,
    measurements: Optional[str] = None,
    notes: Optional[str] = None,
    current_user: dict = Depends(require_roles([UserRole.ADMIN, UserRole.CORTE]))
):
    """Mark cutting as completed. Order must be currently in 'en_corte' status.
    
    Accepts either a JSON body (preferred) or legacy query params (measurements, notes).
    """
    order = await db.orders.find_one({"id": order_id})
    if not order:
        raise HTTPException(status_code=404, detail="Orden no encontrada")
    if order.get("status") != "en_corte":
        raise HTTPException(
            status_code=400,
            detail=f"Solo se puede completar corte si la orden está en estado 'en_corte'. Estado actual: {order.get('status')}"
        )
    p = payload or CuttingCompleteRequest()
    # El PPF se corta sin las medidas de vidrios del técnico; los vidrios sí las necesitan
    window_zones = [z for z in (p.zone_cuts or {}) if not _is_ppf_zone(z)]
    if (window_zones or not p.zone_cuts) and not (order.get("tech_measurements") or {}).get("confirmed_at"):
        raise HTTPException(
            status_code=400,
            detail="El técnico aún no ha colocado las medidas. No se puede completar el corte."
        )
    ppf_plan = _order_ppf_plan(order)
    ppf_zones = {z for z in (p.zone_cuts or {}) if _is_ppf_zone(z)}
    if p.zone_cuts and ppf_plan:
        expected = {PPF_FULL_ZONE} if ppf_plan["scope"] == "full" else {f"ppf:{x}" for x in ppf_plan["parts"]}
        missing = expected - ppf_zones
        if missing:
            raise HTTPException(status_code=400, detail="Registra el corte de PPF: " + ", ".join(_zone_label(z) for z in sorted(missing)))
        if ppf_zones - expected:
            raise HTTPException(status_code=400, detail="Hay cortes de PPF que no corresponden a lo que compró el cliente")
    elif ppf_zones:
        raise HTTPException(status_code=400, detail="Esta orden no tiene servicio PPF")
    # Todo corte de PPF lo aprueba un coordinador antes de cortar
    if ppf_plan and (order.get("ppf_approval") or {}).get("status") != "aprobado":
        raise HTTPException(status_code=400, detail="El corte de PPF aún no está aprobado por un coordinador: envíalo a aprobación")

    # Resolve fields with body taking precedence over query params
    zone_plan = await _plan_zone_cuts(p.zone_cuts, p.cut_model, _order_is_ultrasecure(order)) if p.zone_cuts else None
    final_measurements = p.measurements or measurements or (zone_plan["summary"] if zone_plan else None)
    final_notes = p.notes or notes
    part_measurements = p.part_measurements or {}
    ppf_vehicle_serial = (p.ppf_vehicle_serial or "").strip() or None
    ppf_vehicle_model = (p.ppf_vehicle_model or "").strip() or None
    
    # If part_measurements provided but no aggregated measurements, build a readable summary
    if part_measurements and not final_measurements:
        labels = {
            "panoramico": "Panorámico",
            "vidrio_copiloto": "Vidrio Copiloto",
            "vidrio_piloto": "Vidrio Piloto",
            "vidrio_trasero": "Vidrio Trasero",
            "vidrio_trasero_copiloto": "Vidrio Trasero Copiloto",
            "trasero": "Trasero",
            "luneta": "Luneta",
            "sunroof": "Sunroof",
            "custodias": "Custodias",
        }
        parts_text = []
        for k, v in part_measurements.items():
            if v and str(v).strip():
                parts_text.append(f"{labels.get(k, k)}: {v}")
        final_measurements = "; ".join(parts_text)
    
    update_fields = {
        "cutting_status": "completado",
        "cutting_completed_at": datetime.now(timezone.utc).isoformat(),
        "cutting_completed_by": current_user["id"],
        "cutting_measurements": final_measurements,
        "cutting_notes": final_notes,
        "cutting_part_measurements": part_measurements or None,
        "cutting_part_materials": p.part_materials or None,
        "cutting_zone_cuts": zone_plan["lines"] if zone_plan else None,
        "cutting_model": (p.cut_model or "estandar") if zone_plan else None,
        "cutting_draft": None,  # el borrador ya no sirve: el corte quedó registrado
    }
    if ppf_vehicle_serial is not None:
        update_fields["ppf_vehicle_serial"] = ppf_vehicle_serial
    if ppf_vehicle_model is not None:
        update_fields["ppf_vehicle_model"] = ppf_vehicle_model
    
    await db.orders.update_one({"id": order_id}, {"$set": update_fields})
    
    # Auto-deduct from inventory
    # Modo granular (part_materials) tiene prioridad sobre inventory_item_id agregado
    inventory_deduction = None
    deductions_per_rollo = {}  # {inventory_item_id: meters_used}
    aprovechamientos_created = []  # piezas marcadas como aprovechamiento (no descuentan stock)

    if zone_plan:
        # Cortes por zona: descuenta cada rollo; lo reutilizable queda como aprovechamiento
        deductions_per_rollo.update(zone_plan["per_roll"])
        for ln in zone_plan["lines"]:
            if not ln["reutilizable"]:
                continue
            aprov_doc = {
                "id": str(uuid.uuid4()),
                "order_id": order_id,
                "order_code": order.get("order_code"),
                "part_id": ln["zone"],
                "measurement": f"{ln['metros']} m",
                "meters": ln["metros"],
                "tipo_rollo": ln["material"],
                "source_inventory_item_id": ln.get("inventory_item_id"),
                "reusable_piece_id": ln.get("reusable_piece_id"),
                "reusable_piece_codigo": ln.get("reusable_piece_codigo"),
                "plate": order.get("plate"),
                "client_name": order.get("client_name"),
                "user_id": current_user["id"],
                "user_name": current_user.get("name") or current_user.get("email"),
                "status": "consumido",
                "created_at": datetime.now(timezone.utc).isoformat(),
            }
            await db.aprovechamientos.insert_one(aprov_doc)
            if ln.get("reusable_piece_id"):
                await db.reusable_pieces.update_one({"id": ln["reusable_piece_id"], "status": "disponible"}, {"$set": {
                    "status": "usada", "used_at": aprov_doc["created_at"], "used_by_name": aprov_doc["user_name"],
                    "used_order_id": order_id, "used_order_code": order.get("order_code"), "used_plate": order.get("plate"),
                    "used_zone": ln["zone"], "used_metros": ln["metros"]}})
            aprovechamientos_created.append({"part_id": ln["zone"], "measurement": aprov_doc["measurement"],
                                             "meters": ln["metros"], "tipo_rollo": ln["material"]})
    elif p.part_materials:
        # Agrupar metros por inventory_item_id basado en cada pieza
        for part_id, mat in (p.part_materials or {}).items():
            mat = mat or {}
            measurement = (part_measurements or {}).get(part_id) or ""
            meters = _meters_from_part_measurements({part_id: measurement})

            # Si es aprovechamiento, registrar en colección aprovechamientos
            # y NO descontar del stock del rollo
            if mat.get("is_aprovechamiento"):
                aprov_doc = {
                    "id": str(uuid.uuid4()),
                    "order_id": order_id,
                    "order_code": order.get("order_code"),
                    "part_id": part_id,
                    "measurement": measurement,
                    "meters": round(meters or 0, 2),
                    "tipo_rollo": mat.get("tipo_rollo"),
                    "source_inventory_item_id": mat.get("inventory_item_id"),
                    "plate": order.get("plate"),
                    "client_name": order.get("client_name"),
                    "user_id": current_user["id"],
                    "user_name": current_user.get("name") or current_user.get("email"),
                    "status": "consumido",  # se consumió en este corte
                    "created_at": datetime.now(timezone.utc).isoformat(),
                }
                await db.aprovechamientos.insert_one(aprov_doc)
                aprov_doc.pop("_id", None)
                aprovechamientos_created.append({
                    "part_id": part_id,
                    "measurement": measurement,
                    "meters": aprov_doc["meters"],
                    "tipo_rollo": mat.get("tipo_rollo"),
                })
                continue

            inv_id = mat.get("inventory_item_id")
            if not inv_id:
                continue
            if meters and meters > 0:
                deductions_per_rollo[inv_id] = deductions_per_rollo.get(inv_id, 0) + meters
    elif p.inventory_item_id:
        # Modo legacy (un solo rollo)
        meters_used = p.meters_used
        if meters_used is None:
            meters_used = _meters_from_part_measurements(part_measurements)
        if meters_used and meters_used > 0:
            deductions_per_rollo[p.inventory_item_id] = meters_used

    # Validar todos los rollos antes de descontar: solo un corte extradimensional por rollo, y confirmado
    rollos_to_use = {}
    for inv_id, meters_used in deductions_per_rollo.items():
        rollo = await db.inventory.find_one({"id": inv_id}, {"_id": 0})
        if rollo and rollo.get("tipo_articulo") == "rollo":
            if _check_roll_cut(rollo, meters_used) and not p.confirm_extra_cut:
                raise HTTPException(status_code=400, detail=(
                    f"El rollo {rollo.get('codigo')} solo tiene {rollo.get('metros_restantes') or 0} m: confirma el corte "
                    "extradimensional (el rollo quedará en negativo y se dará de baja)"))
            rollos_to_use[inv_id] = (rollo, meters_used)

    deduction_results = []
    for inv_id, (rollo, meters_used) in rollos_to_use.items():
        res = await _consume_roll(rollo, meters_used, current_user, {
            "type": "deduct_auto_cutting", "reason": f"Corte completado - Orden {order.get('order_code','')}",
            "order_id": order_id}, order)
        deduction_results.append({
            "item_id": inv_id,
            "rollo_codigo": rollo.get("codigo"),
            "rollo_nombre": rollo.get("nombre"),
            "tipo_rollo": rollo.get("tipo_rollo"),
            "meters_used": round(meters_used, 2),
            "new_remaining": res["new_remaining"],
            "extra_cut": res["extra_cut"],
            "dado_de_baja": res["retired"],
        })

    if deduction_results:
        # legacy single-rollo fields kept for backward compatibility
        first = deduction_results[0]
        await db.orders.update_one(
            {"id": order_id},
            {"$set": {
                "inventory_deducted_from": first["item_id"],
                "inventory_meters_used": first["meters_used"],
                "inventory_deductions": deduction_results,
            }}
        )
        inventory_deduction = (
            deduction_results[0] if len(deduction_results) == 1 else {"multi": deduction_results}
        )
    await db.alerts.insert_one({
        "id": str(uuid.uuid4()),
        "type": "corte_completado",
        "title": "Corte Completado",
        "message": f"Corte completado para {order.get('plate')} - {order.get('brand')} {order.get('model')}",
        "order_id": order_id,
        "target_role": "coordinador",
        "read": False,
        "created_at": datetime.now(timezone.utc).isoformat()
    })
    
    # Add to history
    await db.order_history.insert_one({
        "id": str(uuid.uuid4()),
        "order_id": order_id,
        "action": "cutting_completed",
        "status": "en_corte",
        "details": {"measurements": measurements, "notes": notes},
        "user_id": current_user["id"],
        "user_name": current_user.get("name", current_user["email"]),
        "created_at": datetime.now(timezone.utc).isoformat()
    })
    
    return {
        "message": "Corte completado",
        "status": "completado",
        "inventory_deduction": inventory_deduction,
        "aprovechamientos": aprovechamientos_created,
    }


@api_router.put("/cutting/{order_id}/deliver")
async def deliver_cut_material(order_id: str, current_user: dict = Depends(require_roles([UserRole.ADMIN, UserRole.CORTE]))):
    """Corte confirma que entregó el material cortado al técnico → el vehículo queda Por Instalar."""
    order = await db.orders.find_one({"id": order_id}, {"_id": 0})
    if not order:
        raise HTTPException(status_code=404, detail="Orden no encontrada")
    if order.get("status") != OrderStatus.EN_CORTE.value or order.get("cutting_status") != "completado":
        raise HTTPException(status_code=400, detail="Primero completa el corte del material")
    now = datetime.now(timezone.utc).isoformat()
    user_name = current_user.get("name") or current_user.get("email")
    await db.orders.update_one({"id": order_id}, {"$set": {
        "status": OrderStatus.ASIGNADO.value,
        "material_delivered_at": now,
        "material_delivered_by_id": current_user["id"],
        "material_delivered_by_name": user_name,
        "updated_at": now,
    }})
    techs = [t.get("name") for t in _order_techs(order) if t.get("name")]
    await log_order_history(
        order_id, "MATERIAL_ENTREGADO", OrderStatus.EN_CORTE.value, OrderStatus.ASIGNADO.value,
        current_user["id"], user_name, {"technicians": techs},
    )
    for tid in _order_tech_ids(order):
        if tid:
            await db.alerts.insert_one({
                "id": str(uuid.uuid4()),
                "recipient_id": tid,
                "alert_type": AlertType.MATERIAL_ENTREGADO.value,
                "title": "Material entregado · listo para instalar",
                "message": f"{order.get('plate')} - {order.get('brand')} {order.get('model')}: Corte te entregó el material.",
                "order_id": order_id,
                "read": False,
                "created_at": now,
            })
    return {"message": "Material entregado al técnico", "status": OrderStatus.ASIGNADO.value}


# ==================== PIEZAS REUTILIZABLES (retazos de rollo para próximos cortes) ====================
REUSABLE_PIECE_ROLES = [UserRole.ADMIN, UserRole.CORTE, UserRole.COORDINADOR]


class ReusablePieceCreate(BaseModel):
    referencia: str
    largo_cm: float
    ancho_cm: Optional[float] = None
    notes: Optional[str] = None


@api_router.get("/cutting/reusable-pieces")
async def list_reusable_pieces(status: str = "disponible", current_user: dict = Depends(require_roles(REUSABLE_PIECE_ROLES))):
    """Piezas reutilizables registradas en Corte (por defecto las disponibles)."""
    query = {} if status == "todas" else {"status": status}
    return await db.reusable_pieces.find(query, {"_id": 0}).sort("seq", -1).to_list(1000)


@api_router.post("/cutting/reusable-pieces")
async def create_reusable_piece(data: ReusablePieceCreate, current_user: dict = Depends(require_roles(REUSABLE_PIECE_ROLES))):
    if data.referencia not in ROLLS_LIST:
        raise HTTPException(status_code=400, detail="Elige una referencia del inventario de corte")
    if not data.largo_cm or data.largo_cm <= 0:
        raise HTTPException(status_code=400, detail="El largo de la pieza debe ser mayor a 0")
    if data.ancho_cm is not None and data.ancho_cm <= 0:
        raise HTTPException(status_code=400, detail="El ancho de la pieza debe ser mayor a 0")
    counter = await db.counters.find_one_and_update(
        {"id": "reusable_piece"}, {"$inc": {"seq": 1}}, upsert=True, return_document=True)
    seq = int(counter["seq"])
    group = next(g for g in CUTTING_REFERENCE_GROUPS if data.referencia in g["items"])
    doc = {
        "id": str(uuid.uuid4()), "seq": seq, "codigo": f"PR-{seq:04d}",
        "referencia": data.referencia, "grupo": group["label"],
        "largo_cm": round(float(data.largo_cm), 1),
        "ancho_cm": round(float(data.ancho_cm), 1) if data.ancho_cm else None,
        "notes": (data.notes or "").strip() or None,
        "status": "disponible",
        "created_by_id": current_user["id"], "created_by_name": current_user["name"],
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    await db.reusable_pieces.insert_one(dict(doc))
    return doc


@api_router.put("/cutting/reusable-pieces/{piece_id}/discard")
async def discard_reusable_piece(piece_id: str, current_user: dict = Depends(require_roles(REUSABLE_PIECE_ROLES))):
    res = await db.reusable_pieces.update_one(
        {"id": piece_id, "status": "disponible"},
        {"$set": {"status": "descartada", "discarded_at": datetime.now(timezone.utc).isoformat(),
                  "discarded_by_name": current_user["name"]}})
    if not res.modified_count:
        raise HTTPException(status_code=404, detail="La pieza no está disponible")
    return {"message": "Pieza descartada"}


@api_router.get("/aprovechamientos")
async def list_aprovechamientos(current_user: dict = Depends(require_roles([UserRole.ADMIN, UserRole.CORTE, UserRole.COORDINADOR]))):
    """Lista los aprovechamientos registrados (retazos consumidos durante cortes)."""
    items = await db.aprovechamientos.find({}, {"_id": 0}).sort("created_at", -1).to_list(500)
    return items


@api_router.get("/orders/history-by-plate/{plate}")
async def get_orders_by_plate(plate: str, current_user: dict = Depends(get_current_user)):
    """Devuelve órdenes anteriores de una placa (orden por fecha descendente).
    Usado por el módulo de Postventa para reagendar.
    """
    plate_upper = plate.strip().upper()
    if not plate_upper:
        return {"plate": "", "orders": []}
    orders = await db.orders.find(
        {"plate": plate_upper, "status": {"$nin": ["desistimiento"]}},
        {"_id": 0}
    ).sort("created_at", -1).to_list(50)
    
    # Build summary list with key fields
    summary = []
    last_client = None
    for o in orders:
        if not last_client:
            last_client = {
                "client_name": o.get("client_name"),
                "client_phone": o.get("client_phone"),
                "client_email": o.get("client_email"),
                "client_cedula": o.get("client_cedula"),
                "brand": o.get("brand"),
                "model": o.get("model"),
                "year": o.get("year"),
                "color": o.get("color"),
            }
        summary.append({
            "id": o.get("id"),
            "order_code": o.get("order_code"),
            "date": o.get("date"),
            "scheduled_time": o.get("scheduled_time"),
            "status": o.get("status"),
            "services": [{"description": s.get("description") or s.get("service"), "service": s.get("service")} for s in (o.get("services") or [])],
            "final_value": o.get("final_value") or o.get("negotiated_value"),
            "is_postventa": bool(o.get("is_postventa")),
            "postventa_type": o.get("postventa_type"),
        })
    
    return {
        "plate": plate_upper,
        "vehicle_data": last_client,
        "orders": summary,
        "total_orders": len(summary),
    }


def _lookup_summary(orders: list) -> Optional[dict]:
    if not orders:
        return None
    last = orders[0]
    return {
        "total_orders": len(orders),
        "last_order": {
            "id": last.get("id"),
            "order_code": last.get("order_code"),
            "date": last.get("date"),
            "status": last.get("status"),
            "plate": last.get("plate"),
            "services": [s.get("description") or s.get("service") for s in (last.get("services") or [])],
        },
        "client_data": {
            "client_name": last.get("client_name"),
            "client_phone": last.get("client_phone"),
            "client_email": last.get("client_email"),
            "client_cedula": last.get("client_cedula"),
            "plate": last.get("plate"),
            "brand": last.get("brand"),
            "model": last.get("model"),
        },
    }


@api_router.get("/clients/lookup")
async def lookup_existing_client(
    plate: Optional[str] = None,
    document: Optional[str] = None,
    current_user: dict = Depends(get_current_user),
):
    """Detecta si una placa o un documento ya tienen órdenes registradas (para Nueva Cita)."""
    projection = {"_id": 0, "id": 1, "order_code": 1, "date": 1, "status": 1, "plate": 1, "services": 1,
                  "client_name": 1, "client_phone": 1, "client_email": 1, "client_cedula": 1, "brand": 1, "model": 1}
    base = {"status": {"$nin": ["desistimiento"]}}
    result = {"plate": None, "document": None}
    plate_upper = (plate or "").strip().upper()
    if plate_upper:
        orders = await db.orders.find({**base, "plate": plate_upper}, projection).sort("created_at", -1).to_list(50)
        result["plate"] = _lookup_summary(orders)
    doc = (document or "").strip()
    if doc:
        orders = await db.orders.find({**base, "client_cedula": doc}, projection).sort("created_at", -1).to_list(50)
        result["document"] = _lookup_summary(orders)
    return result


# ==================== INVENTORY MODULE ====================
class InventoryItemCreate(BaseModel):
    nombre: str  # nombre legible del articulo
    categoria: str  # 'polarizado', 'ultrasecure', 'ppf', 'accesorio', 'material'
    tipo_articulo: str  # 'rollo' o 'cantidad'
    tipo_rollo: Optional[str] = None  # spectra, black_ceramic, etc. (solo para rollos)
    factura_compra: Optional[str] = None
    metros_iniciales: Optional[float] = None  # para rollos
    cantidad_inicial: Optional[int] = None  # para accesorios/materiales
    costo: float = 0.0
    linked_service: Optional[str] = None  # Servicio que descuenta este artículo
    sede_id: Optional[str] = None  # Sede a la que pertenece el artículo
    fecha_ingreso: Optional[str] = None
    notes: Optional[str] = None
    stock_minimo: Optional[int] = None  # alerta de bajo stock (accesorios/materiales)


class InventoryItemUpdate(BaseModel):
    nombre: Optional[str] = None
    factura_compra: Optional[str] = None
    metros_restantes: Optional[float] = None
    cantidad_restante: Optional[int] = None
    costo: Optional[float] = None
    linked_service: Optional[str] = None
    notes: Optional[str] = None
    active: Optional[bool] = None
    stock_minimo: Optional[int] = None


def _ensure_can_edit_inventory(current_user: dict, categoria: Optional[str]):
    """El rol accesorios solo administra artículos de la categoría accesorio."""
    if current_user["role"] == UserRole.ACCESORIOS.value and categoria != "accesorio":
        raise HTTPException(status_code=403, detail="Solo puedes administrar el inventario de accesorios")


def _gen_inventory_code():
    # Consecutive 5-digit code per category-prefix-ish via timestamp
    import time
    return f"INV-{int(time.time()*1000) % 100000000}"


@api_router.post("/inventory")
async def create_inventory_item(
    item: InventoryItemCreate,
    current_user: dict = Depends(require_roles([UserRole.ADMIN, UserRole.ACCESORIOS]))
):
    """Crear un artículo de inventario (admin; el rol accesorios solo crea accesorios)."""
    _ensure_can_edit_inventory(current_user, item.categoria)
    # Validation
    if item.tipo_articulo == "rollo":
        if not item.tipo_rollo:
            raise HTTPException(status_code=400, detail="tipo_rollo es requerido para rollos")
        if item.metros_iniciales is None or item.metros_iniciales <= 0:
            raise HTTPException(status_code=400, detail="metros_iniciales debe ser > 0 para rollos")
    elif item.tipo_articulo == "cantidad":
        if item.cantidad_inicial is None or item.cantidad_inicial <= 0:
            raise HTTPException(status_code=400, detail="cantidad_inicial debe ser > 0")
    else:
        raise HTTPException(status_code=400, detail="tipo_articulo debe ser 'rollo' o 'cantidad'")
    
    # Get next consecutive code
    last = await db.inventory.find_one({}, sort=[("created_at", -1)])
    seq = (last.get("seq", 0) + 1) if last else 1
    
    # Resolve sede name if sede_id provided
    sede_nombre = None
    if item.sede_id:
        sede = await db.sedes.find_one({"id": item.sede_id}, {"_id": 0})
        if not sede:
            raise HTTPException(status_code=404, detail="Sede no encontrada")
        sede_nombre = sede["nombre"]
    
    now_iso = datetime.now(timezone.utc).isoformat()
    doc = {
        "id": str(uuid.uuid4()),
        "seq": seq,
        "codigo": f"INV-{seq:05d}",
        "nombre": item.nombre,
        "categoria": item.categoria,
        "tipo_articulo": item.tipo_articulo,
        "tipo_rollo": item.tipo_rollo,
        "factura_compra": item.factura_compra,
        "metros_iniciales": item.metros_iniciales,
        "metros_restantes": item.metros_iniciales,
        "cantidad_inicial": item.cantidad_inicial,
        "cantidad_restante": item.cantidad_inicial,
        "costo": item.costo,
        "linked_service": item.linked_service,
        "sede_id": item.sede_id,
        "sede_nombre": sede_nombre,
        "fecha_ingreso": item.fecha_ingreso or now_iso,
        "notes": item.notes,
        "stock_minimo": item.stock_minimo,
        "active": True,
        # Los rollos nuevos quedan en bodega hasta moverlos al stock de corte con la foto de la caja
        **({"en_stock_corte": False} if item.tipo_articulo == "rollo" else {}),
        "created_by": current_user["id"],
        "created_at": now_iso,
        "updated_at": now_iso,
    }
    await db.inventory.insert_one(doc)
    doc.pop("_id", None)
    return doc


@api_router.get("/inventory")
async def list_inventory(
    categoria: Optional[str] = None,
    tipo_articulo: Optional[str] = None,
    current_user: dict = Depends(get_current_user)
):
    """Listar inventario (todos los roles autenticados pueden leer)."""
    query = {"active": True}
    if categoria:
        query["categoria"] = categoria
    if tipo_articulo:
        query["tipo_articulo"] = tipo_articulo
    items = await db.inventory.find(query, {"_id": 0}).sort("seq", -1).to_list(500)
    return items


@api_router.put("/inventory/{item_id}")
async def update_inventory_item(
    item_id: str,
    update: InventoryItemUpdate,
    current_user: dict = Depends(require_roles([UserRole.ADMIN, UserRole.ACCESORIOS]))
):
    """Actualizar artículo de inventario."""
    existing = await db.inventory.find_one({"id": item_id})
    if not existing:
        raise HTTPException(status_code=404, detail="Artículo no encontrado")
    _ensure_can_edit_inventory(current_user, existing.get("categoria"))
    
    fields = {k: v for k, v in update.dict(exclude_unset=True).items() if v is not None}
    fields["updated_at"] = datetime.now(timezone.utc).isoformat()
    await db.inventory.update_one({"id": item_id}, {"$set": fields})
    return {"message": "Artículo actualizado"}


@api_router.delete("/inventory/{item_id}")
async def delete_inventory_item(
    item_id: str,
    current_user: dict = Depends(require_roles([UserRole.ADMIN, UserRole.ACCESORIOS]))
):
    """Soft delete (active=False)."""
    existing = await db.inventory.find_one({"id": item_id}, {"_id": 0, "categoria": 1})
    if not existing:
        raise HTTPException(status_code=404, detail="Artículo no encontrado")
    _ensure_can_edit_inventory(current_user, existing.get("categoria"))
    await db.inventory.update_one(
        {"id": item_id},
        {"$set": {"active": False, "updated_at": datetime.now(timezone.utc).isoformat()}}
    )
    return {"message": "Artículo eliminado"}


ROLL_LOW_METERS = 5  # alerta cuando a una referencia le quedan menos metros que esto
ROLL_ALERT_THRESHOLDS = (5, 3)  # alerta a corte y coordinadores cuando a un rollo le quedan estos metros
ROLL_ALERT_ROLES = ("corte", "coordinador")


def _check_roll_cut(roll: dict, meters: float) -> bool:
    """Valida un corte sobre un rollo. Devuelve True si es el corte extradimensional: el rollo trae más
    material del nominal, así que se permite UN solo corte que lo deje en negativo; después se da de baja."""
    remaining = float(roll.get("metros_restantes") or 0)
    if remaining + 1e-6 >= meters:
        return False
    name = f"{roll.get('codigo')} ({roll.get('nombre')})"
    if remaining <= 0:
        raise HTTPException(status_code=400, detail=f"El rollo {name} está agotado: elige otro rollo")
    if roll.get("extra_cut_used"):
        raise HTTPException(status_code=400,
                            detail=f"El rollo {name} ya tuvo su corte extradimensional: solo tiene {remaining} m y se necesitan {meters} m")
    return True


async def _roll_alert(alert_type: AlertType, title: str, message: str, roll: dict, remaining: float,
                      severity: str, order_id: Optional[str] = None):
    extra = {"category": "rollos", "severity": severity, "inventory_item_id": roll.get("id"),
             "rollo_codigo": roll.get("codigo"), "tipo_rollo": roll.get("tipo_rollo"),
             "metros_restantes": round(remaining, 2)}
    for role in ROLL_ALERT_ROLES:
        await create_alert(role, alert_type, title, message, order_id, extra)


async def _consume_roll(roll: dict, meters: float, user: dict, movement: dict, order: Optional[dict] = None) -> dict:
    """Descuenta metros de un rollo, avisa a corte y coordinadores al llegar a 5 m, 3 m o al agotarse,
    y da de baja el rollo cuando se acaba o queda en negativo por el corte extradimensional."""
    now = datetime.now(timezone.utc).isoformat()
    prev = float(roll.get("metros_restantes") or 0)
    extra_cut = _check_roll_cut(roll, meters)
    new_remaining = round(prev - meters, 2)
    update = {"metros_restantes": new_remaining, "updated_at": now}
    order_code = (order or {}).get("order_code")
    if extra_cut:
        update.update({"extra_cut_used": True, "extra_cut_metros": round(-new_remaining, 2), "extra_cut_at": now,
                       "extra_cut_order_code": order_code, "extra_cut_by_name": user.get("name")})
    retired = new_remaining <= 1e-6
    if retired:
        update.update({"active": False, "agotado": True, "dado_de_baja_at": now, "deactivated_at": now,
                       "deactivated_reason": "Rollo agotado: dado de baja automáticamente"})
    sent = set(roll.get("low_alerts_sent") or [])
    crossed = [t for t in ROLL_ALERT_THRESHOLDS if prev > t >= new_remaining and t not in sent]
    if crossed:
        update["low_alerts_sent"] = sorted(sent | set(crossed), reverse=True)
    await db.inventory.update_one({"id": roll["id"]}, {"$set": update})
    await db.inventory_movements.insert_one({
        "id": str(uuid.uuid4()), "inventory_item_id": roll["id"], "metros": round(meters, 2), "cantidad": None,
        "user_id": user["id"], "user_name": user.get("name") or user.get("email"), "created_at": now,
        "extra_cut": extra_cut, **movement,
    })

    name = f"{roll.get('codigo')} · {roll.get('nombre') or roll.get('tipo_rollo')}"
    order_id = (order or {}).get("id")
    if retired:
        detail = (f"Corte extradimensional de {round(meters, 2)} m: quedó en {new_remaining} m" if extra_cut
                  else "Se usaron todos sus metros")
        await _roll_alert(AlertType.ROLLO_AGOTADO, f"Rollo agotado: {roll.get('codigo')}",
                          f"{name}. {detail}{f' (orden {order_code})' if order_code else ''}. El rollo se dio de baja del inventario.",
                          roll, new_remaining, "critical", order_id)
        ref = roll.get("tipo_rollo")
        if ref:
            left = await db.inventory.find({"active": True, "tipo_articulo": "rollo", "tipo_rollo": ref,
                                            "metros_restantes": {"$gt": 0}}, {"_id": 0, "en_stock_corte": 1}).to_list(200)
            in_cut = sum(1 for r in left if r.get("en_stock_corte") is not False)
            if in_cut == 0:
                where = (f"Hay {len(left)} rollo(s) en bodega: muévelo al stock de corte." if left
                         else "No quedan rollos en inventario: hay que comprar.")
                await _roll_alert(AlertType.ROLLO_FALTANTE, f"Falta rollo de {ref}",
                                  f"El stock de corte se quedó sin rollos de {ref}. {where}", roll, 0,
                                  "critical" if not left else "high", order_id)
    elif crossed:
        t = min(crossed)
        await _roll_alert(AlertType.ROLLO_BAJO, f"Al rollo {roll.get('codigo')} le quedan {new_remaining} m",
                          f"{name}: quedan {new_remaining} m (alerta de {t} m). Ten listo el siguiente rollo de esta referencia.",
                          roll, new_remaining, "high" if t <= 3 else "warning", order_id)
    return {"new_remaining": new_remaining, "extra_cut": extra_cut, "retired": retired}


@api_router.get("/inventory/roll-status")
async def get_roll_status(current_user: dict = Depends(require_roles([UserRole.ADMIN, UserRole.CORTE, UserRole.COORDINADOR]))):
    """Módulo de alertas de rollos: rollos por agotarse (5 m / 3 m), rollos dados de baja y referencias que faltan."""
    fields = {"_id": 0, "id": 1, "codigo": 1, "nombre": 1, "tipo_rollo": 1, "grupo_corte": 1, "metros_restantes": 1,
              "metros_iniciales": 1, "en_stock_corte": 1, "extra_cut_used": 1, "extra_cut_metros": 1,
              "extra_cut_order_code": 1, "dado_de_baja_at": 1, "updated_at": 1}
    low = await db.inventory.find(
        {"active": True, "tipo_articulo": "rollo", "metros_restantes": {"$gt": 0, "$lte": ROLL_ALERT_THRESHOLDS[0]}},
        fields).sort("metros_restantes", 1).to_list(500)
    since = (datetime.now(timezone.utc) - timedelta(days=30)).isoformat()
    retired = await db.inventory.find({"agotado": True, "dado_de_baja_at": {"$gte": since}}, fields) \
        .sort("dado_de_baja_at", -1).to_list(200)
    stock = {}
    async for r in db.inventory.find({"active": True, "tipo_articulo": "rollo", "metros_restantes": {"$gt": 0}},
                                     {"_id": 0, "tipo_rollo": 1, "en_stock_corte": 1, "metros_restantes": 1}):
        s = stock.setdefault(r.get("tipo_rollo"), {"corte": 0, "bodega": 0, "metros_corte": 0.0})
        if r.get("en_stock_corte") is False:
            s["bodega"] += 1
        else:
            s["corte"] += 1
            s["metros_corte"] += float(r.get("metros_restantes") or 0)
    missing = []
    for group in CUTTING_REFERENCE_GROUPS:
        for ref in group["items"]:
            s = stock.get(ref, {"corte": 0, "bodega": 0})
            if s["corte"] == 0:
                missing.append({"tipo_rollo": ref, "grupo": group["label"], "en_bodega": s["bodega"],
                                "severity": "high" if s["bodega"] else "critical"})
    return {"thresholds": list(ROLL_ALERT_THRESHOLDS), "low": low, "retired": retired, "missing": missing}


@api_router.get("/inventory/alerts")
async def get_inventory_alerts(current_user: dict = Depends(get_current_user)):
    """Alertas de bajo stock por referencia de corte: sin rollos (crítica) o con pocos metros."""
    pipeline = [
        {"$match": {"active": True, "tipo_articulo": "rollo", "tipo_rollo": {"$ne": None}, "metros_restantes": {"$gt": 0}}},
        {"$group": {"_id": "$tipo_rollo", "count": {"$sum": 1}, "total_metros": {"$sum": "$metros_restantes"}}},
    ]
    counts = {}
    async for row in db.inventory.aggregate(pipeline):
        counts[row["_id"]] = {"count": row["count"], "total_metros": row["total_metros"]}

    alerts = []
    for ref in ROLLS_LIST:
        info = counts.get(ref, {"count": 0, "total_metros": 0})
        if info["count"] == 0 or info["total_metros"] < ROLL_LOW_METERS:
            alerts.append({
                "tipo_rollo": ref,
                "label": ref,
                "current_count": info["count"],
                "threshold": 1,
                "total_metros_restantes": round(info["total_metros"], 2),
                "severity": "critical" if info["count"] == 0 else "high",
            })
    return {"alerts": alerts, "counts_by_type": counts, "low_meters": ROLL_LOW_METERS}


@api_router.post("/inventory/cutting-rolls/reset")
async def reset_cutting_rolls(current_user: dict = Depends(require_roles([UserRole.ADMIN]))):
    """Deja solo las referencias oficiales de corte: desactiva los rollos anteriores
    (quedan en el historial) y carga 1 rollo nuevo por referencia."""
    now = datetime.now(timezone.utc).isoformat()
    old = await db.inventory.update_many(
        {"$or": [{"tipo_articulo": "rollo"}, {"type": "rollo"}], "active": {"$ne": False}},
        {"$set": {"active": False, "deactivated_at": now, "deactivated_reason": "Reemplazado por el inventario de corte oficial",
                  "updated_at": now}},
    )
    last = await db.inventory.find_one({}, {"_id": 0, "seq": 1}, sort=[("seq", -1)])
    seq = int((last or {}).get("seq") or 0)
    docs = []
    for group in CUTTING_REFERENCE_GROUPS:
        for ref in group["items"]:
            seq += 1
            docs.append({
                "id": str(uuid.uuid4()),
                "seq": seq,
                "codigo": f"INV-{seq:05d}",
                "nombre": ref,
                "categoria": group["categoria"],
                "grupo_corte": group["label"],
                "tipo_articulo": "rollo",
                "tipo_rollo": ref,
                "factura_compra": None,
                "metros_iniciales": DEFAULT_ROLL_METERS,
                "metros_restantes": DEFAULT_ROLL_METERS,
                "cantidad_inicial": None,
                "cantidad_restante": None,
                "costo": 0.0,
                "linked_service": None,
                "sede_id": None,
                "sede_nombre": None,
                "fecha_ingreso": now,
                "notes": "Inventario de corte inicial · 1 rollo por referencia",
                "stock_minimo": None,
                "active": True,
                "en_stock_corte": False,  # en bodega hasta que se lea su caja
                "created_by": current_user["id"],
                "created_at": now,
                "updated_at": now,
            })
    if docs:
        await db.inventory.insert_many(docs)
    return {"message": f"Inventario de corte cargado: {len(docs)} rollos", "deactivated": old.modified_count,
            "created": len(docs), "meters_per_roll": DEFAULT_ROLL_METERS}


# ==================== STOCK DE CORTE · activar rollos leyendo la caja ====================
# Un rollo nuevo queda en bodega (en_stock_corte=False) hasta que se toma la foto de su caja
# y se mueve al stock de corte. Los rollos anteriores a esta función (sin el campo) siguen disponibles.
CUTTING_STOCK_ROLES = [UserRole.ADMIN, UserRole.COORDINADOR, UserRole.CORTE]
ROLL_BOX_MODEL = "claude-opus-5-5"

ROLL_BOX_SCHEMA = {
    "type": "object",
    "properties": {
        "referencia": {"type": ["string", "null"], "description": "Referencia exacta de la lista que corresponde a la caja, o null si ninguna coincide"},
        "marca": {"type": ["string", "null"]},
        "producto": {"type": ["string", "null"], "description": "Nombre del producto tal como aparece en la caja"},
        "porcentaje": {"type": ["string", "null"], "description": "Porcentaje de transmisión de luz (VLT), p. ej. 20%"},
        "ancho": {"type": ["string", "null"], "description": "Ancho del rollo con su unidad, p. ej. 40 in o 1.52 m"},
        "largo": {"type": ["string", "null"], "description": "Largo del rollo con su unidad, p. ej. 100 ft o 30 m"},
        "metros": {"type": ["number", "null"], "description": "Largo del rollo convertido a metros"},
        "lote": {"type": ["string", "null"], "description": "Número de lote (LOT / batch)"},
        "serial": {"type": ["string", "null"], "description": "Número de serie o código del rollo"},
        "fecha": {"type": ["string", "null"], "description": "Fecha de fabricación o vencimiento impresa en la caja"},
        "texto_leido": {"type": "string", "description": "Texto relevante leído en la etiqueta"},
        "confianza": {"type": "string", "enum": ["alta", "media", "baja"]},
    },
    "required": ["referencia", "marca", "producto", "porcentaje", "ancho", "largo", "metros", "lote", "serial",
                 "fecha", "texto_leido", "confianza"],
    "additionalProperties": False,
}


def _roll_box_prompt() -> str:
    refs = "\n".join(f"- {g['label']}: " + " | ".join(g["items"]) for g in CUTTING_REFERENCE_GROUPS)
    return (
        "Esta es la foto de la caja (o la etiqueta) de un rollo de película para vehículos: polarizado, "
        "película de seguridad o PPF. Lee los datos impresos y devuélvelos en el formato pedido.\n\n"
        "En `referencia` escribe exactamente una de estas referencias del inventario si la caja corresponde a ella "
        "(compara marca, línea de producto, porcentaje y medida del rollo, p. ej. 40X100 = 40 pulgadas x 100 pies). "
        "Si ninguna coincide con seguridad, deja `referencia` en null; no inventes una.\n"
        f"{refs}\n\n"
        "Convierte el largo a metros en `metros` (100 ft = 30.48 m). Deja en null lo que no se pueda leer. "
        "En `confianza` indica qué tan seguro estás de la referencia."
    )


async def _read_roll_box(photo: str) -> dict:
    """Lee la foto de la caja con Claude y devuelve los datos estructurados."""
    if not os.environ.get("ANTHROPIC_API_KEY"):
        raise HTTPException(status_code=503, detail="La lectura automática de la caja no está configurada. Escribe los datos a mano.")
    jpeg = await asyncio.to_thread(_compress_data_url_image, photo, 1568, 85)
    if not jpeg:
        raise HTTPException(status_code=400, detail="La foto de la caja no es válida")
    import anthropic
    client = anthropic.AsyncAnthropic()
    try:
        response = await client.beta.messages.create(
            model=ROLL_BOX_MODEL,
            max_tokens=4096,
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            output_config={"format": {"type": "json_schema", "schema": ROLL_BOX_SCHEMA}},
            messages=[{"role": "user", "content": [
                {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                             "data": base64.b64encode(jpeg).decode("ascii")}},
                {"type": "text", "text": _roll_box_prompt()},
            ]}],
        )
    except anthropic.RateLimitError:
        raise HTTPException(status_code=429, detail="El lector de cajas está ocupado. Intenta en un momento.")
    except anthropic.APIStatusError as e:
        logger.error(f"[roll-box] Claude API error {e.status_code}: {e.message}")
        raise HTTPException(status_code=502, detail="No se pudo leer la caja. Escribe los datos a mano.")
    except anthropic.APIConnectionError:
        raise HTTPException(status_code=502, detail="No hay conexión con el lector de cajas. Escribe los datos a mano.")
    if response.stop_reason == "refusal":
        raise HTTPException(status_code=422, detail="No se pudo leer esta foto. Escribe los datos a mano.")
    text = next((b.text for b in response.content if b.type == "text"), "")
    try:
        data = json.loads(text)
    except Exception:
        raise HTTPException(status_code=502, detail="No se pudo interpretar la lectura de la caja")
    if data.get("referencia") not in ROLLS_LIST:
        data["referencia"] = None
    return data


# ==================== CALIDAD · registrar vehículo con una foto (lectura de placa) ====================
PLATE_PHOTO_SCHEMA = {
    "type": "object",
    "properties": {
        "placa": {"type": ["string", "null"], "description": "Placa tal como se lee, solo letras y números, o null si no se ve"},
        "tipo": {"type": "string", "enum": ["carro", "moto", "desconocido"]},
        "marca": {"type": ["string", "null"], "description": "Marca del vehículo si se reconoce"},
        "color": {"type": ["string", "null"]},
        "confianza": {"type": "string", "enum": ["alta", "media", "baja"]},
    },
    "required": ["placa", "tipo", "marca", "color", "confianza"],
    "additionalProperties": False,
}
PLATE_PHOTO_PROMPT = (
    "Esta es la foto de un vehículo tomada en un taller en Colombia. Lee la placa (matrícula). "
    "Las placas de carro en Colombia tienen 3 letras y 3 números (ABC123); las de moto, 3 letras, 2 números y una letra "
    "(ABC12D). Devuelve la placa solo con letras y números, en mayúsculas, sin espacios ni guiones. "
    "Si la placa no se ve o no se puede leer con seguridad, deja `placa` en null; no la inventes. "
    "Indica también la marca y el color del vehículo si se reconocen, y qué tan seguro estás de la placa."
)


def _plate_rx(compact: str) -> dict:
    return {"$regex": "^[\\s.-]*" + "[\\s.-]*".join(re.escape(c) for c in compact) + "[\\s.-]*$", "$options": "i"}


async def _order_for_plate(plate: str, day: Optional[str] = None) -> Optional[dict]:
    """El servicio de esa placa del mismo día (fecha de la cita = hoy en Colombia, o el día indicado).
    Si no hay servicio ese día, no se vincula."""
    compact = re.sub(r"[^A-Z0-9]", "", (plate or "").upper())
    if len(compact) < 5:
        return None
    day = day or get_colombia_time().strftime("%Y-%m-%d")
    proj = {"_id": 0, "id": 1, "plate": 1, "client_name": 1, "brand": 1, "model": 1, "status": 1, "date": 1,
            "order_code": 1, "inspection_photos": 1, "profile_photo_url": 1, "inspection_at": 1}
    return await db.orders.find_one({"plate": _plate_rx(compact), "date": day,
                                     "status": {"$ne": OrderStatus.DESISTIMIENTO.value}}, proj, sort=[("created_at", -1)])


def _order_match(order: Optional[dict]) -> Optional[dict]:
    if not order:
        return None
    return {"order_id": order["id"], "plate": order.get("plate"), "client_name": order.get("client_name"),
            "brand": order.get("brand"), "model": order.get("model"), "status": order.get("status"),
            "date": order.get("date"), "order_code": order.get("order_code"),
            "photos_360": len(order.get("inspection_photos") or []),
            "has_360": bool(order.get("inspection_at"))}


class PlatePhoto(BaseModel):
    photo: str  # data URL de la foto del vehículo


class VehiclePhotoRecord(BaseModel):
    photo: str
    plate: str
    notes: Optional[str] = None


@api_router.post("/quality/read-plate")
async def quality_read_plate(data: PlatePhoto, current_user: dict = Depends(require_roles([UserRole.CALIDAD]))):
    """Calidad toma la foto del vehículo: se lee la placa y se dice si ya hay un vehículo con esa placa."""
    if not os.environ.get("ANTHROPIC_API_KEY"):
        raise HTTPException(status_code=503, detail="La lectura automática de la placa no está configurada. Escríbela a mano.")
    jpeg = await asyncio.to_thread(_compress_data_url_image, data.photo, 1568, 85)
    if not jpeg:
        raise HTTPException(status_code=400, detail="La foto no es válida")
    import anthropic
    client = anthropic.AsyncAnthropic()
    try:
        response = await client.beta.messages.create(
            model=ROLL_BOX_MODEL,
            max_tokens=1024,
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            output_config={"format": {"type": "json_schema", "schema": PLATE_PHOTO_SCHEMA}},
            messages=[{"role": "user", "content": [
                {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                             "data": base64.b64encode(jpeg).decode("ascii")}},
                {"type": "text", "text": PLATE_PHOTO_PROMPT},
            ]}],
        )
    except anthropic.RateLimitError:
        raise HTTPException(status_code=429, detail="El lector de placas está ocupado. Intenta en un momento.")
    except anthropic.APIStatusError as e:
        logger.error(f"[plate] Claude API error {e.status_code}: {e.message}")
        raise HTTPException(status_code=502, detail="No se pudo leer la placa. Escríbela a mano.")
    except anthropic.APIConnectionError:
        raise HTTPException(status_code=502, detail="No hay conexión con el lector de placas. Escríbela a mano.")
    if response.stop_reason == "refusal":
        raise HTTPException(status_code=422, detail="No se pudo leer esta foto. Escribe la placa a mano.")
    text = next((b.text for b in response.content if b.type == "text"), "")
    try:
        read = json.loads(text)
    except Exception:
        raise HTTPException(status_code=502, detail="No se pudo interpretar la lectura de la placa")
    plate = re.sub(r"[^A-Z0-9]", "", str(read.get("placa") or "").upper()) or None
    match = _order_match(await _order_for_plate(plate)) if plate else None
    return {"plate": plate, "tipo": read.get("tipo"), "marca": read.get("marca"), "color": read.get("color"),
            "confianza": read.get("confianza"), "match": match}


@api_router.get("/quality/plate-match/{plate}")
async def quality_plate_match(plate: str, current_user: dict = Depends(require_roles([UserRole.CALIDAD]))):
    """Si se corrige la placa a mano: el vehículo del sistema con esa placa (o null)."""
    return {"match": _order_match(await _order_for_plate(plate)), "registered": await _plate_registered(plate)}


async def _plate_registered(plate: str) -> Optional[dict]:
    """Si esa placa ya tiene fotos registradas por Calidad: es el mismo auto (no se crea otro)."""
    p = _norm_plate(plate)
    if len(p) < 5:
        return None
    n = await db.vehicle_photo_records.count_documents({"plate": p})
    if not n:
        return None
    last = await db.vehicle_photo_records.find_one({"plate": p}, {"_id": 0, "created_at": 1, "taken_by_name": 1}, sort=[("created_at", -1)])
    return {"photos": n, "last_at": last.get("created_at"), "last_by": last.get("taken_by_name")}


@api_router.post("/quality/vehicle-photos")
async def quality_register_vehicle_photo(data: VehiclePhotoRecord, current_user: dict = Depends(require_roles([UserRole.CALIDAD]))):
    """Deja registrada la foto del vehículo con su placa. Si hay un vehículo con esa placa en el sistema,
    la foto se agrega a las fotos de su Revisión 360°."""
    plate = re.sub(r"[^A-Z0-9]", "", (data.plate or "").upper())
    if len(plate) < 5 or len(plate) > 8:
        raise HTTPException(status_code=400, detail="Escribe una placa válida (ej: ABC123)")
    jpeg = await asyncio.to_thread(_compress_data_url_image, data.photo, 1280, 70)
    thumb = await asyncio.to_thread(_compress_data_url_image, data.photo, 320, 60)
    if not jpeg:
        raise HTTPException(status_code=400, detail="La foto no es válida")
    photo_url = "data:image/jpeg;base64," + base64.b64encode(jpeg).decode("ascii")
    now = datetime.now(timezone.utc).isoformat()
    record = {
        "id": str(uuid.uuid4()), "plate": plate, "photo": photo_url,
        "thumb": "data:image/jpeg;base64," + base64.b64encode(thumb).decode("ascii") if thumb else None,
        "notes": (data.notes or "").strip()[:300] or None,
        "order_id": None,
        "taken_by": current_user["id"], "taken_by_name": current_user.get("name"),
        "created_at": now, "date": get_colombia_time().strftime("%Y-%m-%d"),
    }
    await db.vehicle_photo_records.insert_one(dict(record))
    order = await _order_for_plate(plate)
    if order:
        await _link_records_to_order(order["id"], current_user)
    match = _order_match(await _order_for_plate(plate)) if order else None
    return {"id": record["id"], "plate": plate, "linked": bool(order), "match": match}


async def _link_records_to_order(order_id: str, user: Optional[dict] = None) -> int:
    """Vincula al servicio los registros de Calidad de la misma placa y del mismo día:
    - la foto de cada registro nuevo pasa a la Revisión 360° del servicio;
    - si el registro tiene su propia Revisión 360° (fotos, notas y video): cuando el servicio ya está ingresado y
      sin revisión, esa revisión queda como la del servicio (pasa a EN_REVISION); si el servicio ya tenía revisión,
      solo se agregan las fotos; si todavía no ha ingresado, se aplica en su check-in."""
    order = await db.orders.find_one({"id": order_id}, {"_id": 0, "id": 1, "plate": 1, "date": 1, "status": 1,
                                                        "inspection_at": 1, "profile_photo_url": 1})
    if not order or not order.get("date") or order.get("status") == OrderStatus.DESISTIMIENTO.value:
        return 0
    compact = re.sub(r"[^A-Z0-9]", "", (order.get("plate") or "").upper())
    if len(compact) < 5:
        return 0
    recs = await db.vehicle_photo_records.find(
        {"plate": compact, "date": order["date"],
         "$or": [{"order_id": None}, {"order_id": order_id, "inspection.at": {"$ne": None}, "inspection_linked": {"$ne": True}}]},
        {"_id": 0}).sort("created_at", 1).to_list(50)
    if not recs:
        return 0
    now = datetime.now(timezone.utc).isoformat()
    by_id = (user or {}).get("id") or recs[-1].get("taken_by")
    by_name = (user or {}).get("name") or recs[-1].get("taken_by_name")
    new_recs = [r for r in recs if not r.get("order_id")]
    photos: List[str] = [r["photo"] for r in new_recs]
    with_360 = [r for r in recs if (r.get("inspection") or {}).get("at")]
    is_ingresado = order.get("status") == OrderStatus.INGRESADO.value
    apply_360 = None
    done_360: List[str] = []
    if with_360 and (order.get("inspection_at") or is_ingresado):
        for r in with_360:
            photos.extend(r["inspection"].get("photos") or [])
            done_360.append(r["id"])
        if not order.get("inspection_at"):
            apply_360 = with_360[-1]
    update: Dict[str, Any] = {"$set": {"updated_at": now}}
    if photos:
        update["$push"] = {"inspection_photos": {"$each": photos}}
        if not order.get("profile_photo_url"):
            update["$set"]["profile_photo_url"] = photos[0]
    if apply_360:
        insp = apply_360["inspection"]
        video = await db.inspection_videos.find_one({"order_id": f"reg:{apply_360['id']}"}, {"_id": 0})
        if video:
            await db.inspection_videos.update_one({"order_id": order_id}, {"$set": {**video, "order_id": order_id}}, upsert=True)
        update["$set"].update({
            "inspection_video_url": f"/orders/{order_id}/inspection-video" if video else None,
            "inspection_notes": insp.get("notes") or "",
            "status": OrderStatus.EN_REVISION.value,
            "inspection_at": insp["at"],
        })
    if not photos and not apply_360 and not new_recs:
        return 0
    await db.orders.update_one({"id": order_id}, update)
    if new_recs:
        await db.vehicle_photo_records.update_many({"id": {"$in": [r["id"] for r in new_recs]}},
                                                   {"$set": {"order_id": order_id, "linked_at": now}})
    if done_360:
        await db.vehicle_photo_records.update_many({"id": {"$in": done_360}}, {"$set": {"inspection_linked": True}})
    await log_order_history(order_id, "FOTO_REGISTRO_CALIDAD", order.get("status"),
                            OrderStatus.EN_REVISION.value if apply_360 else order.get("status"),
                            by_id, by_name, {"records": len(recs), "revision_360": bool(apply_360)})
    if apply_360:
        await create_alert("coordinador", AlertType.NUEVO_INGRESO, "Vehículo listo para asignación",
                           f"Inspección 360° completada para {order['plate']}", order_id)
    return len(recs)


class RecordInspection(BaseModel):
    photos: List[str] = []
    notes: Optional[str] = None


@api_router.get("/quality/vehicle-photos/{record_id}")
async def quality_get_vehicle_record(record_id: str, current_user: dict = Depends(require_roles([UserRole.CALIDAD]))):
    rec = await db.vehicle_photo_records.find_one({"id": record_id}, {"_id": 0, "photo": 0, "inspection.photos": 0})
    if not rec:
        raise HTTPException(status_code=404, detail="Registro no encontrado")
    order = await _order_for_plate(rec["plate"], rec.get("date"))
    rec["match"] = _order_match(order)
    return rec


@api_router.post("/quality/vehicle-photos/{record_id}/video")
async def quality_record_video(record_id: str, file: UploadFile = File(...),
                               current_user: dict = Depends(require_roles([UserRole.CALIDAD]))):
    if not await db.vehicle_photo_records.find_one({"id": record_id}, {"_id": 0, "id": 1}):
        raise HTTPException(status_code=404, detail="Registro no encontrado")
    data = await file.read()
    if not data:
        raise HTTPException(status_code=400, detail="El video está vacío")
    if len(data) > MAX_INSPECTION_VIDEO_BYTES:
        raise HTTPException(status_code=413, detail="El video supera el tamaño máximo (15 MB)")
    await db.inspection_videos.update_one({"order_id": f"reg:{record_id}"}, {"$set": {
        "order_id": f"reg:{record_id}", "data": BsonBinary(data), "content_type": file.content_type or "video/webm",
        "size": len(data), "uploaded_by": current_user["id"], "created_at": datetime.now(timezone.utc).isoformat()}},
        upsert=True)
    return {"ok": True}


@api_router.post("/quality/vehicle-photos/{record_id}/360")
async def quality_record_inspection(record_id: str, data: RecordInspection,
                                    current_user: dict = Depends(require_roles([UserRole.CALIDAD]))):
    """Revisión 360° de un vehículo registrado con foto. Si hay un servicio de esa placa del mismo día, se vincula."""
    rec = await db.vehicle_photo_records.find_one({"id": record_id}, {"_id": 0, "id": 1, "plate": 1, "date": 1, "order_id": 1})
    if not rec:
        raise HTTPException(status_code=404, detail="Registro no encontrado")
    if rec.get("order_id"):
        linked_order = await db.orders.find_one({"id": rec["order_id"]}, {"_id": 0, "status": 1, "inspection_at": 1})
        if linked_order and linked_order.get("status") == OrderStatus.INGRESADO.value and not linked_order.get("inspection_at"):
            raise HTTPException(status_code=400, detail="Este vehículo ya ingresó: haz la Revisión 360° del servicio")
    photos = []
    for p in (data.photos or [])[:40]:
        jpeg = await asyncio.to_thread(_compress_data_url_image, p, 1280, 70)
        if jpeg:
            photos.append("data:image/jpeg;base64," + base64.b64encode(jpeg).decode("ascii"))
    has_video = bool(await db.inspection_videos.find_one({"order_id": f"reg:{record_id}"}, {"_id": 1}))
    await db.vehicle_photo_records.update_one({"id": record_id}, {"$set": {"inspection": {
        "photos": photos, "notes": (data.notes or "").strip()[:1000] or None, "has_video": has_video,
        "at": datetime.now(timezone.utc).isoformat(), "by_name": current_user.get("name")}}})
    order = await _order_for_plate(rec["plate"], rec.get("date"))
    linked = False
    if order:
        await _link_records_to_order(order["id"], current_user)
        linked = True
    return {"ok": True, "linked": linked, "match": _order_match(await _order_for_plate(rec["plate"], rec.get("date")))}


@api_router.get("/quality/vehicle-photos")
async def quality_list_vehicle_photos(date: Optional[str] = None, current_user: dict = Depends(require_roles([UserRole.CALIDAD]))):
    """Registros de fotos del día (miniaturas)."""
    day = date or get_colombia_time().strftime("%Y-%m-%d")
    rows = await db.vehicle_photo_records.find({"date": day}, {"_id": 0, "photo": 0}).sort("created_at", -1).to_list(300)
    return rows


# ==================== CALIDAD · biblioteca de autos (fotos y videos) ====================
# Rápida: las listas no llevan fotos dentro. Cada foto y video tiene su propio enlace firmado (válido unos días)
# que el navegador guarda en caché; las miniaturas se generan una sola vez y quedan guardadas; los videos se
# sirven por partes (Range) para que empiecen a reproducirse sin descargarlos completos.
import hmac as _hmac
import hashlib as _hashlib
from collections import OrderedDict as _OrderedDict

LIBRARY_ROLES = [UserRole.CALIDAD, UserRole.ADMIN, UserRole.COORDINADOR]
MEDIA_KINDS = {"cover": None, "insp": "inspection_photos", "qual": "quality_photos"}
MEDIA_VIDEO_COLLECTIONS = {"insp": "inspection_videos", "qual": "quality_videos"}


def _media_exp() -> int:
    # Vence al final del día siguiente (UTC): el enlace no cambia durante el día y el navegador lo reutiliza
    day = int(datetime.now(timezone.utc).timestamp()) // 86400
    return (day + 2) * 86400


def _media_sig(path: str, exp: int) -> str:
    return _hmac.new(JWT_SECRET.encode(), f"{path}|{exp}".encode(), _hashlib.sha256).hexdigest()[:32]


def _media_url(path: str) -> str:
    exp = _media_exp()
    return f"/api{path}?e={exp}&s={_media_sig(path, exp)}"


def _media_check(path: str, e: int, sig: str):
    if e < int(datetime.now(timezone.utc).timestamp()) or not _hmac.compare_digest(_media_sig(path, e), sig or ""):
        raise HTTPException(status_code=403, detail="Enlace vencido")


def _photo_urls(order_id: str, kind: str, idx: int, ver: str) -> dict:
    base = f"/media/o/{order_id}/{kind}/{idx}/{ver}"
    return {"thumb": _media_url(base + "/thumb.jpg"), "full": _media_url(base + "/full.jpg")}


def _data_url_bytes(data_url: str) -> Tuple[bytes, str]:
    header, b64 = data_url.split(",", 1)
    mime = header.split(";")[0].replace("data:", "") or "image/jpeg"
    return base64.b64decode(b64), mime


async def _media_photo_source(order_id: str, kind: str, idx: int) -> Optional[str]:
    if kind == "reg":
        rec = await db.vehicle_photo_records.find_one({"id": order_id}, {"_id": 0, "photo": 1})
        return (rec or {}).get("photo")
    if kind == "regi":
        rec = await db.vehicle_photo_records.find_one({"id": order_id}, {"_id": 0, "inspection.photos": {"$slice": [idx, 1]}})
        arr = ((rec or {}).get("inspection") or {}).get("photos") or []
        return arr[0] if arr else None
    if kind == "cover":
        o = await db.orders.find_one({"id": order_id}, {"_id": 0, "profile_photo_url": 1, "inspection_photos": {"$slice": 1}})
        if not o:
            return None
        return o.get("profile_photo_url") or ((o.get("inspection_photos") or [None])[0])
    field = MEDIA_KINDS.get(kind)
    if not field:
        return None
    o = await db.orders.find_one({"id": order_id}, {"_id": 0, field: {"$slice": [idx, 1]}, "id": 1})
    arr = (o or {}).get(field) or []
    return arr[0] if arr else None


@api_router.get("/media/o/{order_id}/{kind}/{idx}/{ver}/{size}.jpg")
async def media_photo(order_id: str, kind: str, idx: int, ver: str, size: str, e: int = 0, s: str = ""):
    _media_check(f"/media/o/{order_id}/{kind}/{idx}/{ver}/{size}.jpg", e, s)
    headers = {"Cache-Control": "private, max-age=604800, immutable"}
    if size == "thumb":
        key = f"{order_id}|{kind}|{idx}|{ver}"
        cached = await db.media_thumbs.find_one({"key": key}, {"_id": 0, "data": 1})
        if cached:
            return FastAPIResponse(content=bytes(cached["data"]), media_type="image/jpeg", headers=headers)
    src = await _media_photo_source(order_id, kind, idx)
    if not src or not str(src).startswith("data:"):
        raise HTTPException(status_code=404, detail="Foto no encontrada")
    if size == "thumb":
        jpeg = await asyncio.to_thread(_compress_data_url_image, src, 360, 62)
        if not jpeg:
            raise HTTPException(status_code=404, detail="Foto no válida")
        await db.media_thumbs.update_one({"key": f"{order_id}|{kind}|{idx}|{ver}"},
                                         {"$set": {"data": jpeg, "at": datetime.now(timezone.utc).isoformat()}}, upsert=True)
        return FastAPIResponse(content=jpeg, media_type="image/jpeg", headers=headers)
    raw, mime = await asyncio.to_thread(_data_url_bytes, src)
    if len(raw) > 700_000:  # foto muy pesada: se entrega reducida
        jpeg = await asyncio.to_thread(_compress_data_url_image, src, 1600, 78)
        if jpeg:
            raw, mime = jpeg, "image/jpeg"
    return FastAPIResponse(content=raw, media_type=mime, headers=headers)


_video_cache: "_OrderedDict[str, Tuple[bytes, str]]" = _OrderedDict()


async def _video_bytes(kind: str, order_id: str) -> Optional[Tuple[bytes, str]]:
    key = f"{kind}|{order_id}"
    if key in _video_cache:
        _video_cache.move_to_end(key)
        return _video_cache[key]
    if kind == "regv":  # video de la Revisión 360° de un registro de Calidad
        doc = await db.inspection_videos.find_one({"order_id": f"reg:{order_id}"})
    else:
        coll = MEDIA_VIDEO_COLLECTIONS.get(kind)
        doc = await db[coll].find_one({"order_id": order_id}) if coll else None
    if not doc:
        return None
    item = (bytes(doc["data"]), doc.get("content_type") or "video/webm")
    _video_cache[key] = item
    while len(_video_cache) > 4:
        _video_cache.popitem(last=False)
    return item


@api_router.get("/media/v/{order_id}/{kind}/{ver}/video")
async def media_video(order_id: str, kind: str, ver: str, request: Request, e: int = 0, s: str = ""):
    _media_check(f"/media/v/{order_id}/{kind}/{ver}/video", e, s)
    item = await _video_bytes(kind, order_id)
    if not item:
        raise HTTPException(status_code=404, detail="Video no encontrado")
    data, mime = item
    size = len(data)
    headers = {"Accept-Ranges": "bytes", "Cache-Control": "private, max-age=604800, immutable"}
    rng = request.headers.get("range")
    m = re.match(r"bytes=(\d*)-(\d*)", rng or "")
    if m and (m.group(1) or m.group(2)):
        if m.group(1):
            start = int(m.group(1))
            end = int(m.group(2)) if m.group(2) else size - 1
        else:
            start = max(0, size - int(m.group(2)))
            end = size - 1
        end = min(end, size - 1, start + 2 * 1024 * 1024 - 1)  # partes de máx. 2 MB
        if start >= size:
            return FastAPIResponse(status_code=416, headers={"Content-Range": f"bytes */{size}"})
        headers["Content-Range"] = f"bytes {start}-{end}/{size}"
        return FastAPIResponse(content=data[start:end + 1], status_code=206, media_type=mime, headers=headers)
    return FastAPIResponse(content=data, media_type=mime, headers=headers)


def _video_url(order_id: str, kind: str, ver: str) -> str:
    return _media_url(f"/media/v/{order_id}/{kind}/{ver}/video")


LIBRARY_ADD_HOURS = 5
# La biblioteca muestra solo lo subido desde el 16-dic-2026 (00:00 en Colombia). No se borra nada: lo anterior
# sigue guardado en cada orden y en los registros, solo no se lista aquí.
LIBRARY_SINCE = "2026-12-16T05:00:00+00:00"
_PLATE_KEY = {"$toUpper": {"$replaceAll": {"input": {"$replaceAll": {"input": {"$replaceAll": {
    "input": {"$ifNull": ["$plate", ""]}, "find": " ", "replacement": ""}}, "find": "-", "replacement": ""}},
    "find": ".", "replacement": ""}}}
_ORDER_HAS_MEDIA = {"$or": [
    {"inspection_at": {"$ne": None}}, {"quality_checked_at": {"$ne": None}},
    {"inspection_video_url": {"$ne": None}}, {"quality_video_url": {"$ne": None}},
]}


def _norm_plate(plate: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", (plate or "").upper())


async def _plate_add_window(plate: str) -> Tuple[Optional[str], Optional[str]]:
    """Desde cuándo y hasta cuándo Calidad puede agregar fotos a ese auto: 5 horas desde su último registro
    (foto registrada, ingreso, Revisión 360° o control de calidad). Las fotos agregadas no alargan el plazo."""
    stamps: List[str] = []
    async for rec in db.vehicle_photo_records.find({"plate": plate, "source": {"$ne": "biblioteca"}},
                                                   {"_id": 0, "created_at": 1, "inspection.at": 1}):
        stamps += [rec.get("created_at"), (rec.get("inspection") or {}).get("at")]
    async for o in db.orders.find({"plate": _plate_rx(plate), "status": {"$ne": OrderStatus.DESISTIMIENTO.value}},
                                  {"_id": 0, "ingreso_at": 1, "inspection_at": 1, "quality_checked_at": 1}):
        stamps += [o.get("ingreso_at"), o.get("inspection_at"), o.get("quality_checked_at")]
    stamps = [x for x in stamps if x]
    if not stamps:
        return None, None
    start = max(stamps)
    try:
        dt = datetime.fromisoformat(start.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
    except Exception:
        return None, None
    return start, (dt + timedelta(hours=LIBRARY_ADD_HOURS)).isoformat()


@api_router.get("/quality/library")
async def quality_library(q: Optional[str] = None, page: int = 1, current_user: dict = Depends(require_roles(LIBRARY_ROLES))):
    """Un auto por placa: sus servicios con fotos o videos y las fotos que registró Calidad (con o sin servicio).
    Sin fotos dentro: cada auto trae el enlace de su miniatura."""
    term = (q or "").strip()
    compact = _norm_plate(term)
    omatch: Dict[str, Any] = dict(_ORDER_HAS_MEDIA)
    rmatch: Dict[str, Any] = {"created_at": {"$gte": LIBRARY_SINCE}}
    if term:
        ors = [{"client_name": {"$regex": re.escape(term), "$options": "i"}},
               {"brand": {"$regex": re.escape(term), "$options": "i"}},
               {"model": {"$regex": re.escape(term), "$options": "i"}}]
        if compact:
            ors.append({"plate": {"$regex": "[\\s.-]*".join(re.escape(c) for c in compact), "$options": "i"}})
            rmatch = {"plate": {"$regex": re.escape(compact)}, "created_at": {"$gte": LIBRARY_SINCE}}
        else:
            rmatch = {"plate": "__ninguna__"}
        omatch = {"$and": [omatch, {"$or": ors}]}
    orders = await db.orders.aggregate([
        {"$match": omatch},
        {"$project": {
            "_id": 0, "id": 1, "key": _PLATE_KEY, "plate": 1, "brand": 1, "model": 1, "client_name": 1, "status": 1,
            "quality_checked_at": 1,
            "_last": {"$ifNull": ["$quality_checked_at", {"$ifNull": ["$inspection_at", "$created_at"]}]},
            "has_cover": {"$or": [{"$gt": [{"$strLenCP": {"$ifNull": ["$profile_photo_url", ""]}}, 0]},
                                  {"$gt": [{"$size": {"$ifNull": ["$inspection_photos", []]}}, 0]}]},
            "cover_ver": {"$concat": [{"$toString": {"$strLenCP": {"$ifNull": ["$profile_photo_url", ""]}}}, "-",
                                      {"$toString": {"$size": {"$ifNull": ["$inspection_photos", []]}}}]},
            "photos": {"$add": [{"$size": {"$ifNull": ["$inspection_photos", []]}}, {"$size": {"$ifNull": ["$quality_photos", []]}}]},
            "videos": {"$add": [{"$cond": [{"$ifNull": ["$inspection_video_url", False]}, 1, 0]},
                                {"$cond": [{"$ifNull": ["$quality_video_url", False]}, 1, 0]}]},
        }},
        {"$match": {"_last": {"$gte": LIBRARY_SINCE}}},
    ], allowDiskUse=True).to_list(20000)
    recs = await db.vehicle_photo_records.aggregate([
        {"$match": rmatch},
        {"$sort": {"created_at": -1}},
        {"$group": {"_id": "$plate", "n": {"$sum": 1}, "last": {"$first": "$created_at"}, "last_id": {"$first": "$id"},
                    "unlinked": {"$sum": {"$cond": [{"$eq": ["$order_id", None]}, 1, 0]}},
                    "extra": {"$sum": {"$cond": [{"$eq": ["$order_id", None]}, {"$size": {"$ifNull": ["$inspection.photos", []]}}, 0]}},
                    "videos": {"$sum": {"$cond": [{"$and": [{"$eq": ["$order_id", None]}, {"$eq": ["$inspection.has_video", True]}]}, 1, 0]}}}},
    ], allowDiskUse=True).to_list(20000)
    cars: Dict[str, Dict[str, Any]] = {}
    for o in sorted(orders, key=lambda x: x.get("_last") or ""):
        k = o.get("key") or ""
        if not k:
            continue
        c = cars.setdefault(k, {"plate": k, "services": 0, "photos": 0, "videos": 0, "quality": False, "last": ""})
        c["services"] += 1
        c["photos"] += o.get("photos") or 0
        c["videos"] += o.get("videos") or 0
        c["quality"] = c["quality"] or bool(o.get("quality_checked_at"))
        c.update({"brand": o.get("brand"), "model": o.get("model"), "client_name": o.get("client_name"), "status": o.get("status")})
        if (o.get("_last") or "") >= c["last"]:
            c["last"] = o.get("_last") or c["last"]
        if o.get("has_cover"):
            c["thumb"] = _photo_urls(o["id"], "cover", 0, o.get("cover_ver") or "0")["thumb"]
    for g in recs:
        k = g["_id"]
        c = cars.setdefault(k, {"plate": k, "services": 0, "photos": 0, "videos": 0, "quality": False, "last": ""})
        c["photos"] += (g.get("unlinked") or 0) + (g.get("extra") or 0)
        c["videos"] += g.get("videos") or 0
        c["registros"] = g["n"]
        if (g.get("last") or "") > c["last"]:
            c["last"] = g["last"]
        if not c.get("thumb"):
            c["thumb"] = _photo_urls(g["last_id"], "reg", 0, "0")["thumb"]
    items = sorted(cars.values(), key=lambda c: c.get("last") or "", reverse=True)
    page = max(1, page)
    size = 40
    total = len(items)
    rows = items[(page - 1) * size: page * size]
    for c in rows:
        c["registered_only"] = c["services"] == 0
    return {"items": rows, "total": total, "page": page, "pages": max(1, -(-total // size))}


@api_router.get("/quality/library/plate/{plate}")
async def quality_library_plate(plate: str, current_user: dict = Depends(require_roles(LIBRARY_ROLES))):
    """Todo lo de un auto (una placa): fotos registradas por Calidad con fecha y hora, y cada servicio con su
    Revisión 360°, control de calidad y videos. Dice si Calidad todavía puede agregar fotos (5 horas)."""
    plate = _norm_plate(plate)
    if len(plate) < 5:
        raise HTTPException(status_code=400, detail="Placa no válida")
    records = await db.vehicle_photo_records.aggregate([
        {"$match": {"plate": plate, "created_at": {"$gte": LIBRARY_SINCE}}}, {"$sort": {"created_at": -1}},
        {"$project": {"_id": 0, "id": 1, "created_at": 1, "taken_by_name": 1, "notes": 1, "order_id": 1, "source": 1,
                      "len": {"$strLenCP": "$photo"},
                      "insp_at": "$inspection.at", "insp_notes": "$inspection.notes", "insp_video": "$inspection.has_video",
                      "insp_lens": {"$map": {"input": {"$ifNull": ["$inspection.photos", []]}, "in": {"$strLenCP": "$$this"}}}}},
    ]).to_list(300)
    rec_lens = set()
    out_recs = []
    for rr in records:
        rec_lens.add(rr["len"])
        rec_lens.update(rr.get("insp_lens") or [])
        out_recs.append({
            "id": rr["id"], "at": rr.get("created_at"), "by": rr.get("taken_by_name"), "notes": rr.get("notes"),
            "linked": bool(rr.get("order_id")), "added": rr.get("source") == "biblioteca",
            **_photo_urls(rr["id"], "reg", 0, str(rr["len"])),
            "inspection": ({"at": rr["insp_at"], "notes": rr.get("insp_notes"),
                            "photos": [_photo_urls(rr["id"], "regi", i, str(n)) for i, n in enumerate(rr.get("insp_lens") or [])],
                            "video": _video_url(rr["id"], "regv", "1") if rr.get("insp_video") else None}
                           if rr.get("insp_at") else None),
        })
    orders = await db.orders.aggregate([
        {"$match": {"$and": [{"plate": _plate_rx(plate)}, _ORDER_HAS_MEDIA]}},
        {"$project": {
            "_id": 0, "id": 1, "plate": 1, "brand": 1, "model": 1, "color": 1, "client_name": 1, "status": 1, "date": 1,
            "order_code": 1, "inspection_notes": 1, "inspection_at": 1, "quality_notes": 1, "quality_checked_at": 1,
            "quality_by_name": 1, "inspection_video_url": 1, "quality_video_url": 1, "created_at": 1,
            "insp_lens": {"$map": {"input": {"$ifNull": ["$inspection_photos", []]}, "in": {"$strLenCP": "$$this"}}},
            "qual_lens": {"$map": {"input": {"$ifNull": ["$quality_photos", []]}, "in": {"$strLenCP": "$$this"}}},
        }},
        {"$match": {"$expr": {"$gte": [{"$ifNull": ["$quality_checked_at", {"$ifNull": ["$inspection_at", "$created_at"]}]}, LIBRARY_SINCE]}}},
        {"$sort": {"created_at": -1}},
    ], allowDiskUse=True).to_list(50)
    services = []
    for o in orders:
        oid = o["id"]
        v360 = o.pop("inspection_video_url", None)
        vq = o.pop("quality_video_url", None)
        o["inspection_photos"] = [_photo_urls(oid, "insp", i, str(n)) for i, n in enumerate(o.pop("insp_lens")) if n not in rec_lens]
        o["quality_photos"] = [_photo_urls(oid, "qual", i, str(n)) for i, n in enumerate(o.pop("qual_lens"))]
        o["video_360"] = _video_url(oid, "insp", _hashlib.md5(v360.encode()).hexdigest()[:8]) if v360 else None
        o["video_quality"] = _video_url(oid, "qual", _hashlib.md5(vq.encode()).hexdigest()[:8]) if vq else None
        services.append(o)
    if not services and not out_recs:
        raise HTTPException(status_code=404, detail="No hay fotos de ese vehículo")
    start, until = await _plate_add_window(plate)
    head = services[0] if services else {}
    now = datetime.now(timezone.utc).isoformat()
    return {
        "plate": plate, "brand": head.get("brand"), "model": head.get("model"), "color": head.get("color"),
        "client_name": head.get("client_name"), "status": head.get("status"),
        "registros": out_recs, "services": services,
        "add_until": until, "can_add": current_user["role"] == UserRole.CALIDAD.value and bool(until) and now < until,
    }


class LibraryAddPhotos(BaseModel):
    photos: List[str]
    notes: Optional[str] = None


@api_router.post("/quality/library/plate/{plate}/photos")
async def quality_library_add_photos(plate: str, data: LibraryAddPhotos, current_user: dict = Depends(require_roles([UserRole.CALIDAD]))):
    """Calidad agrega fotos a un auto de la biblioteca, hasta 5 horas después de su último registro.
    Cada foto queda con su fecha y hora; si hay un servicio de esa placa hoy, se vincula."""
    plate = _norm_plate(plate)
    if not data.photos:
        raise HTTPException(status_code=400, detail="Toma al menos una foto")
    if len(data.photos) > 10:
        raise HTTPException(status_code=400, detail="Máximo 10 fotos a la vez")
    _, until = await _plate_add_window(plate)
    if not until:
        raise HTTPException(status_code=404, detail="Ese vehículo no está en la biblioteca")
    if datetime.now(timezone.utc).isoformat() >= until:
        raise HTTPException(status_code=403, detail=f"Ya pasaron las {LIBRARY_ADD_HOURS} horas para agregar fotos a este vehículo")
    day = get_colombia_time().strftime("%Y-%m-%d")
    added = 0
    for ph in data.photos:
        jpeg = await asyncio.to_thread(_compress_data_url_image, ph, 1280, 70)
        if not jpeg:
            continue
        await db.vehicle_photo_records.insert_one({
            "id": str(uuid.uuid4()), "plate": plate, "photo": "data:image/jpeg;base64," + base64.b64encode(jpeg).decode("ascii"),
            "thumb": None, "notes": (data.notes or "").strip()[:300] or None, "order_id": None, "source": "biblioteca",
            "taken_by": current_user["id"], "taken_by_name": current_user.get("name"),
            "created_at": datetime.now(timezone.utc).isoformat(), "date": day,
        })
        added += 1
    if not added:
        raise HTTPException(status_code=400, detail="Las fotos no son válidas")
    order = await _order_for_plate(plate)
    if order:
        await _link_records_to_order(order["id"], current_user)
    return {"added": added, "linked": bool(order), "add_until": until}


class RollBoxRead(BaseModel):
    photo: str  # data URL de la foto de la caja


@api_router.post("/inventory/cutting-stock/read-box")
async def read_roll_box(data: RollBoxRead, current_user: dict = Depends(require_roles(CUTTING_STOCK_ROLES))):
    """Lee la caja del rollo y sugiere el rollo en bodega que corresponde."""
    box = await _read_roll_box(data.photo)
    candidates = []
    if box.get("referencia"):
        candidates = await db.inventory.find(
            {"active": True, "tipo_articulo": "rollo", "tipo_rollo": box["referencia"], "en_stock_corte": False},
            {"_id": 0, "id": 1, "codigo": 1, "nombre": 1, "metros_restantes": 1},
        ).sort("seq", 1).to_list(20)
    return {"box": box, "candidates": candidates}


class CuttingStockMove(BaseModel):
    item_id: Optional[str] = None  # rollo en bodega; si falta se crea uno nuevo con la referencia
    referencia: str
    photo: str
    metros: Optional[float] = None
    box: Optional[Dict[str, Any]] = None  # datos leídos / corregidos de la caja


@api_router.post("/inventory/cutting-stock")
async def move_to_cutting_stock(data: CuttingStockMove, current_user: dict = Depends(require_roles(CUTTING_STOCK_ROLES))):
    """Mueve un rollo al stock de corte con la foto de su caja: queda activo para usar en Corte."""
    if data.referencia not in ROLLS_LIST:
        raise HTTPException(status_code=400, detail="Elige una referencia del inventario de corte")
    jpeg = await asyncio.to_thread(_compress_data_url_image, data.photo, 1280, 75)
    if not jpeg:
        raise HTTPException(status_code=400, detail="Toma la foto de la caja del rollo")
    metros = round(float(data.metros), 2) if data.metros else None
    if metros is not None and metros <= 0:
        raise HTTPException(status_code=400, detail="Los metros del rollo deben ser mayores a 0")
    now = datetime.now(timezone.utc).isoformat()
    group = next(g for g in CUTTING_REFERENCE_GROUPS if data.referencia in g["items"])
    box = {k: v for k, v in (data.box or {}).items() if k in ROLL_BOX_SCHEMA["properties"]}

    if data.item_id:
        item = await db.inventory.find_one({"id": data.item_id, "active": True}, {"_id": 0})
        if not item or item.get("tipo_articulo") != "rollo":
            raise HTTPException(status_code=404, detail="Rollo no encontrado")
        if item.get("en_stock_corte") is not False:
            raise HTTPException(status_code=400, detail=f"El rollo {item.get('codigo')} ya está en el stock de corte")
        if item.get("tipo_rollo") != data.referencia:
            raise HTTPException(status_code=400, detail=f"La caja es {data.referencia} pero el rollo {item.get('codigo')} es {item.get('tipo_rollo')}")
    else:
        last = await db.inventory.find_one({}, {"_id": 0, "seq": 1}, sort=[("seq", -1)])
        seq = int((last or {}).get("seq") or 0) + 1
        item = {
            "id": str(uuid.uuid4()), "seq": seq, "codigo": f"INV-{seq:05d}",
            "nombre": data.referencia, "categoria": group["categoria"], "grupo_corte": group["label"],
            "tipo_articulo": "rollo", "tipo_rollo": data.referencia, "factura_compra": None,
            "metros_iniciales": metros or DEFAULT_ROLL_METERS, "metros_restantes": metros or DEFAULT_ROLL_METERS,
            "cantidad_inicial": None, "cantidad_restante": None, "costo": 0.0, "linked_service": None,
            "sede_id": None, "sede_nombre": None, "fecha_ingreso": now, "notes": "Creado al mover al stock de corte",
            "stock_minimo": None, "active": True, "en_stock_corte": False,
            "created_by": current_user["id"], "created_at": now, "updated_at": now,
        }
        await db.inventory.insert_one(dict(item))

    await db.roll_box_photos.update_one(
        {"item_id": item["id"]},
        {"$set": {"item_id": item["id"], "data": BsonBinary(jpeg), "content_type": "image/jpeg",
                  "uploaded_by": current_user["id"], "created_at": now}},
        upsert=True,
    )
    update = {
        "en_stock_corte": True,
        "stock_corte_at": now,
        "stock_corte_by_id": current_user["id"],
        "stock_corte_by_name": current_user["name"],
        "datos_caja": box or None,
        "lote": box.get("lote") or item.get("lote"),
        "serial": box.get("serial") or item.get("serial"),
        "caja_foto_url": f"/inventory/{item['id']}/box-photo",
        "updated_at": now,
    }
    # Metros reales de la caja, solo si el rollo aún no se ha usado
    if metros and data.item_id and (item.get("metros_restantes") or 0) >= (item.get("metros_iniciales") or 0) - 1e-6:
        update.update({"metros_iniciales": metros, "metros_restantes": metros})
    await db.inventory.update_one({"id": item["id"]}, {"$set": update})
    item.update(update)
    item.pop("_id", None)
    return {"message": f"Rollo {item['codigo']} activo en el stock de corte", "item": item}


async def _ensure_rolls_per_reference(by_id: str, by_name: str) -> dict:
    """Deja cada referencia de corte con 1 rollo activo en el stock de corte y 1 rollo en bodega.
    Si no hay rollo en corte, se mueve uno de bodega (sin foto de la caja) o se crea; luego, si la
    referencia quedó sin rollo en bodega, se crea uno nuevo de DEFAULT_ROLL_METERS."""
    now = datetime.now(timezone.utc).isoformat()
    rolls = await db.inventory.find(
        {"active": True, "tipo_articulo": "rollo", "tipo_rollo": {"$in": ROLLS_LIST}, "metros_restantes": {"$gt": 0}},
        {"_id": 0, "id": 1, "tipo_rollo": 1, "en_stock_corte": 1, "seq": 1},
    ).sort("seq", 1).to_list(5000)
    last = await db.inventory.find_one({}, {"_id": 0, "seq": 1}, sort=[("seq", -1)])
    seq = int((last or {}).get("seq") or 0)
    stamp = {"en_stock_corte": True, "stock_corte_at": now, "stock_corte_by_id": by_id,
             "stock_corte_by_name": by_name, "stock_corte_sin_foto": True, "updated_at": now}

    def new_roll(group, ref, in_cutting):
        nonlocal seq
        seq += 1
        return {
            "id": str(uuid.uuid4()), "seq": seq, "codigo": f"INV-{seq:05d}",
            "nombre": ref, "categoria": group["categoria"], "grupo_corte": group["label"],
            "tipo_articulo": "rollo", "tipo_rollo": ref, "factura_compra": None,
            "metros_iniciales": DEFAULT_ROLL_METERS, "metros_restantes": DEFAULT_ROLL_METERS,
            "cantidad_inicial": None, "cantidad_restante": None, "costo": 0.0, "linked_service": None,
            "sede_id": None, "sede_nombre": None, "fecha_ingreso": now,
            "notes": "1 rollo por referencia · " + ("activado en el stock de corte" if in_cutting else "inventario de bodega"),
            "stock_minimo": None, "active": True, "created_by": by_id, "created_at": now, "updated_at": now,
            **(stamp if in_cutting else {"en_stock_corte": False}),
        }

    moved, created, bodega_created, already = [], [], [], []
    for group in CUTTING_REFERENCE_GROUPS:
        for ref in group["items"]:
            mine = [r for r in rolls if r["tipo_rollo"] == ref]
            bodega = [r for r in mine if r.get("en_stock_corte") is False]
            if any(r.get("en_stock_corte") is not False for r in mine):
                already.append(ref)
            elif bodega:
                await db.inventory.update_one({"id": bodega[0]["id"]}, {"$set": stamp})
                bodega = bodega[1:]
                moved.append(ref)
            else:
                await db.inventory.insert_one(new_roll(group, ref, True))
                created.append(ref)
            if not bodega:
                await db.inventory.insert_one(new_roll(group, ref, False))
                bodega_created.append(ref)
    return {
        "message": (f"Stock de corte: {len(moved)} rollos movidos de bodega, {len(created)} creados, {len(already)} ya estaban"
                    f" · bodega: {len(bodega_created)} rollos creados"),
        "moved": moved, "created": created, "already": already, "bodega_created": bodega_created,
    }


@api_router.post("/inventory/cutting-stock/one-per-reference")
async def activate_one_roll_per_reference(current_user: dict = Depends(require_roles([UserRole.ADMIN]))):
    """Cada referencia queda con 1 rollo en el stock de corte y 1 en bodega."""
    return await _ensure_rolls_per_reference(current_user["id"], current_user["name"])


@api_router.get("/inventory/{item_id}/box-photo")
async def get_roll_box_photo(item_id: str, current_user: dict = Depends(get_current_user)):
    doc = await db.roll_box_photos.find_one({"item_id": item_id})
    if not doc:
        raise HTTPException(status_code=404, detail="Este rollo no tiene foto de la caja")
    return FastAPIResponse(content=bytes(doc["data"]), media_type=doc.get("content_type") or "image/jpeg")


@api_router.post("/inventory/{item_id}/deduct")
async def deduct_inventory(
    item_id: str,
    metros: Optional[float] = None,
    cantidad: Optional[int] = None,
    reason: Optional[str] = None,
    order_id: Optional[str] = None,
    current_user: dict = Depends(require_roles([UserRole.ADMIN, UserRole.CORTE, UserRole.COORDINADOR]))
):
    """Descontar uso de un artículo. Para rollos pasa metros; para accesorios pasa cantidad."""
    item = await db.inventory.find_one({"id": item_id})
    if not item:
        raise HTTPException(status_code=404, detail="Artículo no encontrado")
    
    update = {"updated_at": datetime.now(timezone.utc).isoformat()}
    if item["tipo_articulo"] == "rollo":
        if metros is None or metros <= 0:
            raise HTTPException(status_code=400, detail="metros > 0 requerido")
        order = await db.orders.find_one({"id": order_id}, {"_id": 0, "id": 1, "order_code": 1}) if order_id else None
        res = await _consume_roll(item, metros, current_user, {"type": "deduct", "reason": reason, "order_id": order_id}, order)
        return {"message": "Descuento registrado", "remaining": res["new_remaining"],
                "extra_cut": res["extra_cut"], "dado_de_baja": res["retired"]}
    else:
        if cantidad is None or cantidad <= 0:
            raise HTTPException(status_code=400, detail="cantidad > 0 requerida")
        new_remaining = max(0, (item.get("cantidad_restante") or 0) - cantidad)
        update["cantidad_restante"] = new_remaining
    
    await db.inventory.update_one({"id": item_id}, {"$set": update})
    
    # Log usage
    await db.inventory_movements.insert_one({
        "id": str(uuid.uuid4()),
        "inventory_item_id": item_id,
        "type": "deduct",
        "metros": metros,
        "cantidad": cantidad,
        "reason": reason,
        "order_id": order_id,
        "user_id": current_user["id"],
        "user_name": current_user.get("name") or current_user.get("email"),
        "created_at": datetime.now(timezone.utc).isoformat(),
    })
    return {"message": "Descuento registrado", "remaining": update.get("metros_restantes") or update.get("cantidad_restante")}


@api_router.get("/inventory/movements")
async def list_inventory_movements(
    item_id: Optional[str] = None,
    limit: int = 100,
    current_user: dict = Depends(get_current_user)
):
    """Historial de movimientos del inventario."""
    query = {}
    if item_id:
        query["inventory_item_id"] = item_id
    movements = await db.inventory_movements.find(query, {"_id": 0}).sort("created_at", -1).to_list(limit)
    return movements


class InventoryRestock(BaseModel):
    cantidad: int
    factura_compra: Optional[str] = None
    notes: Optional[str] = None


@api_router.post("/inventory/{item_id}/restock")
async def restock_inventory(
    item_id: str,
    data: InventoryRestock,
    current_user: dict = Depends(require_roles([UserRole.ADMIN, UserRole.ACCESORIOS])),
):
    """Ingresar unidades a un artículo por cantidad (p. ej. llegó mercancía de accesorios)."""
    item = await db.inventory.find_one({"id": item_id, "active": True}, {"_id": 0})
    if not item:
        raise HTTPException(status_code=404, detail="Artículo no encontrado")
    _ensure_can_edit_inventory(current_user, item.get("categoria"))
    if item.get("tipo_articulo") != "cantidad":
        raise HTTPException(status_code=400, detail="Solo se pueden ingresar unidades a artículos por cantidad")
    if data.cantidad is None or data.cantidad <= 0:
        raise HTTPException(status_code=400, detail="La cantidad debe ser mayor a 0")

    now = datetime.now(timezone.utc).isoformat()
    await db.inventory.update_one(
        {"id": item_id},
        {"$inc": {"cantidad_restante": data.cantidad, "cantidad_inicial": data.cantidad},
         "$set": {"updated_at": now}},
    )
    await db.inventory_movements.insert_one({
        "id": str(uuid.uuid4()),
        "inventory_item_id": item_id,
        "type": "ingreso",
        "cantidad": data.cantidad,
        "reason": data.notes or (f"Factura {data.factura_compra}" if data.factura_compra else "Ingreso de unidades"),
        "factura_compra": data.factura_compra,
        "user_id": current_user["id"],
        "user_name": current_user.get("name") or current_user.get("email"),
        "created_at": now,
    })
    updated = await db.inventory.find_one({"id": item_id}, {"_id": 0})
    return updated


# Auto-deduction helper (used by cutting complete)
def _meters_from_part_measurements(part_measurements: Optional[Dict[str, str]]) -> float:
    """Suma los metros lineales consumidos (en metros) a partir de las medidas por pieza.
    Toma la dimensión mayor de cada AxB (en cm) y la convierte a metros.
    """
    if not part_measurements:
        return 0.0
    total_m = 0.0
    import re
    for v in part_measurements.values():
        if not v or not str(v).strip():
            continue
        s = str(v).lower()
        nums = re.findall(r"\d+(?:[\.,]\d+)?", s)
        if not nums:
            continue
        try:
            dims = [float(x.replace(",", ".")) for x in nums[:2]]
            cm = max(dims) if dims else 0
            total_m += cm / 100.0
        except ValueError:
            continue
    return round(total_m, 2)

# ============================================================
# PAGOS · FACTURACIÓN ELECTRÓNICA · AUTORIZACIÓN DE SALIDA
# ============================================================
import base64 as _b64_pay


class PaymentRegister(BaseModel):
    order_id: str
    amount: float
    method: str  # ver PAYMENT_METHODS
    reference: Optional[str] = None
    notes: Optional[str] = None
    receipt: Optional[str] = None  # comprobante: data URL de imagen o PDF
    receipt_name: Optional[str] = None


# Métodos de abono/pago ('tarjeta' y 'otro' quedan para pagos anteriores)
PAYMENT_METHODS = ["efectivo", "breb", "nequi", "daviplata", "davivienda", "bancolombia", "tarjeta_debito", "tarjeta_credito",
                   "transferencia", "tarjeta", "otro"]
RECEIPT_MAX_BYTES = 8 * 1024 * 1024


def _decode_receipt(data_url: str) -> tuple:
    """Comprobante → (bytes, content_type). Las imágenes se comprimen a JPEG; los PDF se guardan tal cual."""
    if not data_url or "," not in data_url:
        raise HTTPException(status_code=400, detail="El comprobante no es válido")
    header = data_url.split(",", 1)[0].lower()
    if "application/pdf" in header:
        try:
            raw = base64.b64decode(data_url.split(",", 1)[1])
        except Exception:
            raise HTTPException(status_code=400, detail="El comprobante no es válido")
        if not raw.startswith(b"%PDF"):
            raise HTTPException(status_code=400, detail="El PDF del comprobante no es válido")
        if len(raw) > RECEIPT_MAX_BYTES:
            raise HTTPException(status_code=400, detail="El comprobante pesa más de 8 MB")
        return raw, "application/pdf"
    if header.startswith("data:image/"):
        jpeg = _compress_data_url_image(data_url, 1800, 80)
        if not jpeg:
            raise HTTPException(status_code=400, detail="No se pudo leer la imagen del comprobante")
        return jpeg, "image/jpeg"
    raise HTTPException(status_code=400, detail="El comprobante debe ser una imagen o un PDF")


def _order_balance(order: dict) -> Dict[str, float]:
    total = float(order.get("final_value") or order.get("negotiated_value") or 0)
    paid = float(order.get("amount_paid") or 0)
    retention = _order_retention(order)
    return {"total": round(total, 2), "paid": round(paid, 2), "retention": round(retention, 2),
            "balance": round(max(total - retention - paid, 0), 2)}


async def _send_email_with_attachments(
    recipient: str,
    subject: str,
    html: str,
    attachments: List[Dict[str, Any]] = None,
) -> Optional[str]:
    """Send email via Resend with optional attachments (base64 bytes)."""
    if not RESEND_API_KEY or not recipient:
        return None
    params = {
        "from": SENDER_EMAIL,
        "to": [recipient],
        "subject": subject,
        "html": html,
    }
    if attachments:
        params["attachments"] = attachments
    try:
        res = await asyncio.to_thread(resend.Emails.send, params)
        return (res or {}).get("id") if isinstance(res, dict) else None
    except Exception as e:
        logger.error(f"[email] Resend send failed: {e}")
        return None


def _pdf_attachment(name: str, data: bytes) -> Dict[str, Any]:
    return {"filename": name, "content": list(data)}


def _photo_attachment(name: str, data_url: str) -> Optional[Dict[str, Any]]:
    if not data_url:
        return None
    try:
        raw = data_url.split(",", 1)[1] if data_url.startswith("data:") else data_url
        return {"filename": name, "content": list(_b64_pay.b64decode(raw))}
    except Exception:
        return None


@api_router.post("/payments")
async def register_payment(
    data: PaymentRegister,
    current_user: dict = Depends(require_roles([UserRole.ADMIN, UserRole.FACTURACION, UserRole.ASESOR, UserRole.COORDINADOR])),
):
    """Registra un abono/pago sobre una orden. Acumula en order.amount_paid."""
    if data.amount is None or data.amount <= 0:
        raise HTTPException(status_code=400, detail="El monto debe ser mayor a 0")
    if data.method not in PAYMENT_METHODS:
        raise HTTPException(status_code=400, detail="Elige un método de pago válido")
    receipt = await asyncio.to_thread(_decode_receipt, data.receipt) if data.receipt else None
    order = await db.orders.find_one({"id": data.order_id}, {"_id": 0})
    if not order:
        raise HTTPException(status_code=404, detail="Orden no encontrada")

    if order.get("requires_invoice") and not order.get("retention_applied"):
        raise HTTPException(
            status_code=409,
            detail="El cliente solicitó factura: registra primero la retención (o márcala como 'no aplica') "
                   "en Clientes por facturar y después el abono.",
        )

    bal_before = _order_balance(order)
    if data.amount > bal_before["balance"] + 0.01:
        raise HTTPException(
            status_code=400,
            detail=f"El monto excede el saldo pendiente ({bal_before['balance']:.0f}).",
        )

    payment_doc = {
        "id": str(uuid.uuid4()),
        "order_id": data.order_id,
        "order_code": order.get("order_code"),
        "plate": order.get("plate"),
        "client_name": order.get("client_name"),
        "client_cedula": order.get("client_cedula"),
        "amount": round(float(data.amount), 2),
        "method": data.method,
        "reference": data.reference,
        "notes": data.notes,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "created_by": current_user["id"],
        "created_by_name": current_user["name"],
        "has_receipt": bool(receipt),
        "receipt_type": receipt[1] if receipt else None,
        "receipt_name": ((data.receipt_name or "").strip()[:120] or None) if receipt else None,
    }
    if receipt:
        await db.payment_receipts.insert_one({
            "payment_id": payment_doc["id"], "order_id": data.order_id, "data": BsonBinary(receipt[0]),
            "content_type": receipt[1], "filename": payment_doc["receipt_name"],
            "uploaded_by": current_user["id"], "created_at": payment_doc["created_at"],
        })
    await db.payments.insert_one(payment_doc)
    payment_doc.pop("_id", None)

    new_paid = round(bal_before["paid"] + float(data.amount), 2)
    total = bal_before["total"]
    new_balance = round(max(total - bal_before["retention"] - new_paid, 0), 2)
    update = {
        "amount_paid": new_paid,
        "last_payment_at": payment_doc["created_at"],
        "updated_at": payment_doc["created_at"],
    }
    if new_balance <= 0.01 and total > 0:
        update["ready_for_delivery"] = True
        # Si estaba en TERMINADO_FALTA_PAGO o servicio_completado, marcarlo como pagado
        if order.get("status") in (OrderStatus.SERVICIO_COMPLETADO.value, OrderStatus.TERMINADO_FALTA_PAGO.value):
            update["status"] = OrderStatus.TERMINADO_PAGADO.value
            update["payment_method"] = order.get("payment_method") or data.method
            update["paid_at"] = payment_doc["created_at"]
    await db.orders.update_one({"id": data.order_id}, {"$set": update})

    await log_order_history(
        data.order_id, "PAGO_REGISTRADO",
        order.get("status", ""), order.get("status", ""),
        current_user["id"], current_user["name"],
        {"amount": data.amount, "method": data.method, "reference": data.reference,
         "balance_after": new_balance},
    )

    # Enviar estado de cuenta por email si hay correo del cliente
    email_id = None
    if order.get("client_email"):
        try:
            order_after = await db.orders.find_one({"id": data.order_id}, {"_id": 0})
            payments = await db.payments.find(
                {"order_id": data.order_id}, {"_id": 0}
            ).sort("created_at", 1).to_list(100)
            pdf_bytes = build_payment_statement(order_after, payments)
            html = (
                f"<div style='font-family:Arial,sans-serif;color:#0f172a;'>"
                f"<h2 style='color:#00e0d1'>Recibimos tu pago</h2>"
                f"<p>Hola <b>{order.get('client_name')}</b>,</p>"
                f"<p>Registramos un abono de <b>${data.amount:,.0f}</b> "
                f"({PAYMENT_METHOD_LABELS.get(data.method, data.method)}) para la orden <b>{order.get('order_code')}</b>.</p>"
                f"<p>Saldo pendiente: <b>${new_balance:,.0f}</b>.</p>"
                f"<p>Adjuntamos el estado de cuenta en PDF.</p>"
                f"<p style='color:#64748b;font-size:12px'>— PolarizadosYA!</p>"
                f"</div>"
            )
            email_id = await _send_email_with_attachments(
                order["client_email"],
                f"Estado de cuenta · Orden {order.get('order_code')}",
                html,
                [_pdf_attachment(f"estado_cuenta_{order.get('order_code')}.pdf", pdf_bytes)],
            )
        except Exception as e:
            logger.error(f"[payment-email] {e}")

    return {
        "message": "Pago registrado",
        "payment": payment_doc,
        "balance": new_balance,
        "total": total,
        "paid": new_paid,
        "ready_for_delivery": new_balance <= 0.01 and total > 0,
        "email_sent": bool(email_id),
    }


@api_router.get("/payments")
async def list_payments(
    q: Optional[str] = None,
    current_user: dict = Depends(require_roles([UserRole.ADMIN, UserRole.FACTURACION, UserRole.ASESOR, UserRole.COORDINADOR])),
):
    """Lista pagos, opcionalmente filtrados por placa o cedula (case-insensitive)."""
    filt: Dict[str, Any] = {}
    if q:
        rx = re.compile(re.escape(q), re.IGNORECASE)
        filt["$or"] = [
            {"plate": rx},
            {"client_cedula": rx},
            {"client_name": rx},
            {"order_code": rx},
        ]
    items = await db.payments.find(filt, {"_id": 0}).sort("created_at", -1).to_list(200)
    return items


@api_router.get("/payments/order/{order_id}")
async def payments_for_order(order_id: str, current_user: dict = Depends(get_current_user)):
    items = await db.payments.find({"order_id": order_id}, {"_id": 0}).sort("created_at", 1).to_list(100)
    return items


# ==================== COMPROBANTES · revisión de gerencia ====================
RECEIPT_REVIEW_ROLES = [UserRole.ADMIN, UserRole.GERENCIA]
REVIEW_STATUSES = ["pendiente", "confirmado", "rechazado"]


@api_router.get("/payments/review")
async def payments_for_review(
    status: Optional[str] = None,  # pendiente | confirmado | rechazado (vacío = todos)
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    method: Optional[str] = None,
    q: Optional[str] = None,
    current_user: dict = Depends(require_roles(RECEIPT_REVIEW_ROLES)),
):
    """Todos los pagos registrados con el estado de revisión de su comprobante (los anteriores cuentan como pendientes)."""
    filt: Dict[str, Any] = {}
    if date_from or date_to:
        start, end = range_bounds(date_from or "2000-01-01", date_to or get_colombia_time().strftime("%Y-%m-%d"))
        filt["created_at"] = {"$gte": start, "$lt": end}
    if method:
        filt["method"] = method
    if q:
        rx = re.compile(re.escape(q.strip()), re.IGNORECASE)
        filt["$or"] = [{"plate": rx}, {"client_name": rx}, {"order_code": rx}, {"reference": rx}, {"client_cedula": rx}]
    items = await db.payments.find(filt, {"_id": 0}).sort("created_at", -1).to_list(2000)
    for it in items:
        it["review_status"] = it.get("review_status") or "pendiente"
    counts = {st: {"count": 0, "amount": 0.0} for st in REVIEW_STATUSES}
    for it in items:
        c = counts[it["review_status"]]
        c["count"] += 1
        c["amount"] = round(c["amount"] + float(it.get("amount") or 0), 2)
    if status in REVIEW_STATUSES:
        items = [it for it in items if it["review_status"] == status]
    return {"items": items, "counts": counts}


def _local_day(iso: Optional[str]) -> Optional[str]:
    """Fecha local de Colombia (AAAA-MM-DD) de una fecha ISO guardada en UTC."""
    try:
        dt = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone(timedelta(hours=-5))).strftime("%Y-%m-%d")
    except Exception:
        return None


def _is_ppf_service(s: dict) -> bool:
    return "ppf" in f"{s.get('service') or ''} {s.get('description') or ''}".lower()


@api_router.get("/management/consolidation")
async def services_consolidation(
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    current_user: dict = Depends(require_roles(RECEIPT_REVIEW_ROLES)),
):
    """Consolidación de servicios (Gerencia): los pagos del periodo agrupados por orden y por método de pago,
    con el valor del servicio, IVA, PPF / polarizado y si Gerencia ya confirmó cada pago."""
    today = get_colombia_time().strftime("%Y-%m-%d")
    date_from, date_to = date_from or today, date_to or date_from or today
    start, end = range_bounds(date_from, date_to)
    pays = await db.payments.find({"created_at": {"$gte": start, "$lt": end}},
                                  {"_id": 0}).sort("created_at", 1).to_list(5000)
    order_ids = list({p["order_id"] for p in pays if p.get("order_id")})
    orders = {o["id"]: o async for o in db.orders.find(
        {"id": {"$in": order_ids}},
        {"_id": 0, "id": 1, "order_code": 1, "plate": 1, "brand": 1, "model": 1, "client_name": 1, "final_value": 1,
         "negotiated_value": 1, "tax_base": 1, "iva_amount": 1, "requires_invoice": 1, "services": 1, "amount_paid": 1,
         "status": 1, "is_postventa": 1, "created_by_name": 1, "retention_applied": 1, "retention_snapshot": 1, "is_test": 1})}

    def blank():
        return {"amount": 0.0, "count": 0, "confirmado": 0.0, "pendiente": 0.0, "rechazado": 0.0}
    methods: Dict[str, dict] = {}
    days: Dict[str, Dict[str, float]] = {}
    rows: Dict[str, dict] = {}
    for p in pays:
        amt = round(float(p.get("amount") or 0), 2)
        st = p.get("review_status") or "pendiente"
        m = p.get("method") or "otro"
        day = _local_day(p.get("created_at")) or date_from
        mm = methods.setdefault(m, blank())
        mm["amount"] += amt; mm["count"] += 1; mm[st] = mm.get(st, 0) + amt
        days.setdefault(day, {})
        days[day][m] = days[day].get(m, 0) + amt
        o = orders.get(p.get("order_id")) or {}
        key = p.get("order_id") or p["id"]
        if key not in rows:
            services = o.get("services") or []
            ppf = sum(float(s.get("price") or 0) for s in services if _is_ppf_service(s))
            others = sum(float(s.get("price") or 0) for s in services if not _is_ppf_service(s))
            total = float(o.get("final_value") or o.get("negotiated_value") or 0)
            iva = o.get("iva_amount")
            if iva is None:
                iva = _retention_base(o)["iva"] if o else 0
            rows[key] = {
                "order_id": p.get("order_id"), "order_code": o.get("order_code") or p.get("order_code"),
                "day": day, "plate": o.get("plate") or p.get("plate"), "brand": o.get("brand"), "model": o.get("model"),
                "client_name": o.get("client_name") or p.get("client_name"), "advisor": o.get("created_by_name"),
                "order_total": round(total, 2), "iva": round(float(iva or 0), 2), "ppf": round(ppf, 2),
                "polarizado": round(others, 2), "requires_invoice": bool(o.get("requires_invoice")),
                "balance": _order_balance(o)["balance"] if o else 0, "status": o.get("status"),
                "is_postventa": bool(o.get("is_postventa")), "is_test": bool(o.get("is_test") or p.get("is_test")),
                "by_method": {}, "paid": 0.0, "payments": [],
            }
        r = rows[key]
        r["by_method"][m] = round(r["by_method"].get(m, 0) + amt, 2)
        r["paid"] = round(r["paid"] + amt, 2)
        r["payments"].append({k: p.get(k) for k in ("id", "method", "amount", "reference", "notes", "created_at",
                                                     "created_by_name", "has_receipt", "review_note", "reviewed_by_name")}
                             | {"review_status": st})
    out_rows = sorted(rows.values(), key=lambda r: (r["day"], r["payments"][0]["created_at"] or ""))
    for i, r in enumerate(out_rows, 1):
        r["n"] = i
        sts = {x["review_status"] for x in r["payments"]}
        r["review"] = "rechazado" if "rechazado" in sts else ("confirmado" if sts == {"confirmado"} else "pendiente")
    for mm in methods.values():
        for k in ("amount", "confirmado", "pendiente", "rechazado"):
            mm[k] = round(mm[k], 2)
    totals = {
        "paid": round(sum(m["amount"] for m in methods.values()), 2),
        "confirmado": round(sum(m["confirmado"] for m in methods.values()), 2),
        "pendiente": round(sum(m["pendiente"] for m in methods.values()), 2),
        "rechazado": round(sum(m["rechazado"] for m in methods.values()), 2),
        "payments": len(pays), "orders": len(out_rows),
        "iva": round(sum(r["iva"] for r in out_rows), 2), "ppf": round(sum(r["ppf"] for r in out_rows), 2),
        "polarizado": round(sum(r["polarizado"] for r in out_rows), 2),
        "order_total": round(sum(r["order_total"] for r in out_rows), 2),
    }
    return {"date_from": date_from, "date_to": date_to, "rows": out_rows, "methods": methods,
            "days": [{"day": d, "by_method": {k: round(v, 2) for k, v in bm.items()}, "total": round(sum(bm.values()), 2)}
                     for d, bm in sorted(days.items())],
            "totals": totals, "has_test": any(r["is_test"] for r in out_rows)}


class PaymentReview(BaseModel):
    action: str  # confirmar | rechazar | reabrir
    note: Optional[str] = None
    pin: Optional[str] = None  # PIN para confirmar el pago


# PIN con el que Gerencia confirma los pagos (por defecto 0000; se puede cambiar en Configuración y se guarda cifrado)
PAYMENT_CONFIRM_PIN_KEY = "payment_confirm_pin"
PAYMENT_CONFIRM_PIN_DEFAULT = "0000"
_confirm_pin_fails: Dict[str, List[datetime]] = {}


async def _check_payment_confirm_pin(pin: Optional[str], user_id: str):
    """Confirmar un pago se hace con el PIN personal de quien confirma (desde el 11-dic-2026; antes un PIN común)."""
    await _check_own_pin(user_id, pin, "confirmar el pago")


@api_router.put("/settings/payment-confirm-pin")
async def update_payment_confirm_pin(data: BookingPinUpdate, current_user: dict = Depends(require_roles([UserRole.ADMIN, UserRole.GERENCIA], strict=True))):
    """Cambia el PIN para confirmar pagos (4 a 10 dígitos). Se guarda cifrado."""
    pin = (data.pin or "").strip()
    if not pin.isdigit() or not 4 <= len(pin) <= 10:
        raise HTTPException(status_code=400, detail="El PIN debe ser numérico de 4 a 10 dígitos")
    await db.settings.update_one({"key": PAYMENT_CONFIRM_PIN_KEY}, {"$set": {
        "key": PAYMENT_CONFIRM_PIN_KEY, "value_hash": hash_password(pin), "updated_at": datetime.now(timezone.utc).isoformat(),
        "updated_by": current_user["id"], "updated_by_name": current_user.get("name")}}, upsert=True)
    return {"message": "PIN para confirmar pagos actualizado"}


@api_router.put("/payments/{payment_id}/review")
async def review_payment_receipt(payment_id: str, data: PaymentReview, current_user: dict = Depends(require_roles(RECEIPT_REVIEW_ROLES))):
    """Gerencia confirma o rechaza el comprobante del pago (o lo devuelve a pendiente)."""
    pay = await db.payments.find_one({"id": payment_id}, {"_id": 0})
    if not pay:
        raise HTTPException(status_code=404, detail="Pago no encontrado")
    note = (data.note or "").strip() or None
    now = datetime.now(timezone.utc).isoformat()
    if data.action == "confirmar":
        await _check_payment_confirm_pin(data.pin, current_user["id"])
        update = {"review_status": "confirmado"}
    elif data.action == "rechazar":
        if not note:
            raise HTTPException(status_code=400, detail="Escribe el motivo del rechazo")
        update = {"review_status": "rechazado"}
    elif data.action == "reabrir":
        update = {"review_status": "pendiente"}
    else:
        raise HTTPException(status_code=400, detail="Acción no válida")
    update.update({"review_note": note, "reviewed_at": now, "reviewed_by_id": current_user["id"],
                   "reviewed_by_name": current_user["name"]})
    await db.payments.update_one({"id": payment_id}, {"$set": update})
    if data.action == "rechazar" and pay.get("created_by"):
        await db.alerts.insert_one({
            "id": str(uuid.uuid4()), "recipient_id": pay["created_by"], "alert_type": AlertType.COMPROBANTE_PAGO.value,
            "title": f"Comprobante rechazado · {pay.get('plate')}",
            "message": f"Gerencia rechazó el comprobante del pago de ${float(pay.get('amount') or 0):,.0f} "
                       f"({PAYMENT_METHOD_LABELS.get(pay.get('method'), pay.get('method'))}): {note}",
            "order_id": pay.get("order_id"), "read": False, "created_at": now,
        })
    pay.update(update)
    return pay


@api_router.get("/payments/{payment_id}/receipt")
async def payment_receipt(
    payment_id: str,
    current_user: dict = Depends(require_roles([UserRole.ADMIN, UserRole.FACTURACION, UserRole.ASESOR, UserRole.COORDINADOR, UserRole.GERENCIA])),
):
    """Comprobante adjunto al abono (imagen JPEG o PDF)."""
    doc = await db.payment_receipts.find_one({"payment_id": payment_id})
    if not doc:
        raise HTTPException(status_code=404, detail="Este pago no tiene comprobante")
    return FastAPIResponse(content=bytes(doc["data"]), media_type=doc.get("content_type") or "image/jpeg")


@api_router.get("/orders-with-balance")
async def orders_with_balance(
    q: Optional[str] = None,
    only_pending: bool = False,
    current_user: dict = Depends(require_roles([UserRole.ADMIN, UserRole.FACTURACION, UserRole.ASESOR, UserRole.COORDINADOR])),
):
    """Órdenes recientes con su saldo. Filtro opcional por placa/cédula."""
    filt: Dict[str, Any] = {
        "status": {"$in": [
            OrderStatus.INGRESADO.value, OrderStatus.EN_REVISION.value,
            OrderStatus.EN_CORTE.value, OrderStatus.ASIGNADO.value,
            OrderStatus.EN_PROCESO.value, OrderStatus.EN_CALIDAD.value, OrderStatus.SERVICIO_COMPLETADO.value,
            OrderStatus.TERMINADO_FALTA_PAGO.value, OrderStatus.TERMINADO_PAGADO.value,
        ]},
    }
    if q:
        rx = re.compile(re.escape(q), re.IGNORECASE)
        filt["$or"] = [
            {"plate": rx}, {"client_cedula": rx},
            {"client_name": rx}, {"order_code": rx},
        ]
    cursor = db.orders.find(filt, {"_id": 0}).sort("ingreso_at", -1).limit(200)
    out = []
    async for o in cursor:
        b = _order_balance(o)
        if only_pending and b["balance"] <= 0.01:
            continue
        out.append({
            "id": o["id"],
            "order_code": o.get("order_code"),
            "plate": o.get("plate"),
            "brand": o.get("brand"),
            "model": o.get("model"),
            "client_name": o.get("client_name"),
            "client_cedula": o.get("client_cedula"),
            "client_phone": o.get("client_phone"),
            "client_email": o.get("client_email"),
            "status": o.get("status"),
            "ingreso_at": o.get("ingreso_at"),
            "payment_method": o.get("payment_method"),
            "requires_invoice": bool(o.get("requires_invoice")),
            "retention_applied": bool(o.get("retention_applied")),
            "retention_snapshot": o.get("retention_snapshot"),
            "profile_photo_url": o.get("profile_photo_url"),
            **b,
        })
    return out


@api_router.get("/orders-pending-release")
async def orders_pending_release(
    current_user: dict = Depends(require_roles([UserRole.ADMIN, UserRole.FACTURACION, UserRole.COORDINADOR,
                                                UserRole.CALIDAD, UserRole.SEGURIDAD])),
):
    """Listo para entrega: calidad aprobada (o flujo anterior sin calidad) y aún no entregados."""
    cursor = db.orders.find(
        {"status": {"$in": [
            OrderStatus.SERVICIO_COMPLETADO.value,
            OrderStatus.TERMINADO_FALTA_PAGO.value,
            OrderStatus.TERMINADO_PAGADO.value,
        ]},
         "delivered_at": {"$in": [None]}},
        {"_id": 0},
    ).sort("service_completed_at", -1).limit(200)
    out = []
    async for o in cursor:
        b = _order_balance(o)
        out.append({
            "id": o["id"],
            "order_code": o.get("order_code"),
            "plate": o.get("plate"),
            "brand": o.get("brand"),
            "model": o.get("model"),
            "client_name": o.get("client_name"),
            "client_phone": o.get("client_phone"),
            "client_email": o.get("client_email"),
            "status": o.get("status"),
            "service_completed_at": o.get("service_completed_at"),
            "ready_for_delivery": bool(o.get("ready_for_delivery")),
            "profile_photo_url": o.get("profile_photo_url"),
            "release_authorized_at": o.get("release_authorized_at"),
            "release_authorized_by": o.get("release_authorized_by_name"),
            "quality_status": o.get("quality_status"),
            "quality_checked_at": o.get("quality_checked_at"),
            "quality_by_name": o.get("quality_by_name"),
            "exit_certificate": o.get("exit_certificate"),
            "security_exit_at": o.get("security_exit_at"),
            "security_exit_by_name": o.get("security_exit_by_name"),
            "certificate_blockers": _certificate_blockers(o) if not o.get("exit_certificate") else [],
            "payment_status": _payment_status(o) if b["total"] > 0 else "paid",
            **b,
        })
    return out


@api_router.post("/orders/{order_id}/authorize-release")
async def authorize_release(
    order_id: str,
    current_user: dict = Depends(require_roles([UserRole.ADMIN, UserRole.FACTURACION, UserRole.COORDINADOR])),
):
    """Autoriza la salida del auto. Requiere saldo = 0."""
    order = await db.orders.find_one({"id": order_id}, {"_id": 0})
    if not order:
        raise HTTPException(status_code=404, detail="Orden no encontrada")
    b = _order_balance(order)
    if b["balance"] > 0.01:
        raise HTTPException(
            status_code=400,
            detail=f"No se puede autorizar salida: falta pago de ${b['balance']:,.0f}",
        )
    if order.get("quality_required") and order.get("quality_status") != "aprobado":
        raise HTTPException(status_code=400, detail="No se puede autorizar salida: falta aprobar el control de calidad")
    now = datetime.now(timezone.utc).isoformat()
    await db.orders.update_one(
        {"id": order_id},
        {"$set": {
            "release_authorized": True,
            "release_authorized_at": now,
            "release_authorized_by": current_user["id"],
            "release_authorized_by_name": current_user["name"],
            "ready_for_delivery": True,
            "updated_at": now,
        }},
    )
    await log_order_history(
        order_id, "SALIDA_AUTORIZADA",
        order.get("status", ""), order.get("status", ""),
        current_user["id"], current_user["name"], {},
    )
    return {"message": "Salida autorizada", "release_authorized_at": now}


# ==================== CONTROL DE CALIDAD ====================
# Cuestionario por tipo de servicio. Cada pregunta se responde: ok | no_ok | na
QUALITY_CHECKLIST = {
    "general": {
        "label": "Revisión general",
        "items": [
            ("gen_limpieza_ext", "Vehículo limpio por fuera (sin huellas, residuos ni agua)"),
            ("gen_limpieza_int", "Interior limpio: tapicería, tablero y pisos sin residuos"),
            ("gen_sin_danos", "Sin rayones, golpes o daños nuevos frente a la Revisión 360°"),
            ("gen_pertenencias", "Pertenencias y accesorios del cliente en su lugar"),
            ("gen_electrico", "Luces, vidrios eléctricos y tablero funcionan sin testigos nuevos"),
        ],
    },
    "polarizado": {
        "label": "Polarizado",
        "items": [
            ("pol_burbujas", "Sin burbujas, pliegues ni contaminación (polvo, pelos)"),
            ("pol_bordes", "Bordes uniformes, sin despegues ni luz en los filos"),
            ("pol_tono", "Tono / % de opacidad igual al contratado en cada vidrio"),
            ("pol_ventanas", "Ventanas suben y bajan sin rozar la película"),
            ("pol_desempanador", "Desempañador trasero intacto y funcionando"),
        ],
    },
    "ultrasecure": {
        "label": "Ultrasecure",
        "items": [
            ("us_adhesion", "Película de seguridad bien adherida, sin burbujas ni ondas"),
            ("us_bordes", "Bordes sellados y recortes limpios"),
            ("us_vision", "Visibilidad nítida, sin distorsión"),
            ("us_ventanas", "Ventanas suben y bajan correctamente"),
        ],
    },
    "ppf": {
        "label": "PPF",
        "items": [
            ("ppf_burbujas", "Sin burbujas, levantamientos ni marcas de agua atrapada"),
            ("ppf_bordes", "Bordes envueltos o sellados, sin despegues"),
            ("ppf_cortes", "Sin marcas de cuchilla en la pintura"),
            ("ppf_partes", "Todas las partes contratadas están cubiertas"),
            ("ppf_acabado", "Acabado uniforme (brillante / mate) según lo contratado"),
        ],
    },
    "sunroof": {
        "label": "Sunroof",
        "items": [
            ("sun_pelicula", "Película del sunroof sin burbujas y con bordes limpios"),
            ("sun_funciona", "Sunroof y cortinilla abren y cierran sin rozar"),
        ],
    },
    "accesorios": {
        "label": "Accesorios",
        "items": [
            ("acc_instalados", "Todos los accesorios de la orden quedaron instalados"),
            ("acc_funcionan", "Accesorios probados y funcionando (cámaras, luces, etc.)"),
            ("acc_firmes", "Tuercas, pernos y piezas firmes y bien ajustadas"),
        ],
    },
    "detailing": {
        "label": "Detailing",
        "items": [
            ("det_superficie", "Superficies sin hologramas, manchas ni residuos de producto"),
            ("det_aplicacion", "Cera / manto / recubrimiento aplicado de forma uniforme"),
            ("det_rincones", "Rincones, emblemas y juntas sin restos de producto"),
        ],
    },
    "latoneria_pintura": {
        "label": "Latonería y pintura",
        "items": [
            ("lat_acabado", "Acabado y color iguales al resto de la carrocería"),
            ("lat_ajuste", "Piezas alineadas y bien ajustadas"),
        ],
    },
}


def _service_category(svc: dict) -> Optional[str]:
    svc_id = (svc.get("service") or "").lower()
    desc = (svc.get("description") or "").lower()
    if svc_id in ("sunroof_adicional", "sunroof"):
        return "sunroof"
    if svc_id.startswith("acc_"):
        return "accesorios"
    for cat_key, cat in SERVICES_CATALOG.items():
        if any(x.get("id") == svc_id for x in (cat.get("services") or [])):
            return cat_key
        for g in (cat.get("groups") or []):
            if any(o.get("id") == svc_id for o in (g.get("options") or [])):
                return cat_key
    if "ppf" in svc_id or "ppf" in desc:
        return "ppf"
    if "ultrasecure" in svc_id or "ultrasecure" in desc:
        return "ultrasecure"
    if "accesorio" in desc:
        return "accesorios"
    if any(k in svc_id or k in desc for k in ("polarizado", "optik", "ceramic", "mixto")):
        return "polarizado"
    return None


def _quality_sections(order: dict) -> List[dict]:
    """Secciones del cuestionario según los servicios de la orden (siempre incluye la revisión general)."""
    cats = []
    for svc in (order.get("services") or []):
        if not isinstance(svc, dict):
            continue
        cat = _service_category(svc)
        if cat and cat not in cats and cat in QUALITY_CHECKLIST:
            cats.append(cat)
        parts = [str(p).lower() for p in (svc.get("parts") or [])]
        extras = " ".join(str(e.get("nombre") or e.get("id") or "") for e in (svc.get("extras") or []) if isinstance(e, dict)).lower()
        if ("sunroof" in parts or "sunroof" in extras) and "sunroof" not in cats:
            cats.append("sunroof")
    order_keys = ["general", "polarizado", "ultrasecure", "ppf", "sunroof", "accesorios", "detailing", "latoneria_pintura"]
    keys = ["general"] + [k for k in order_keys if k in cats]
    return [
        {"id": k, "label": QUALITY_CHECKLIST[k]["label"],
         "items": [{"id": i, "label": label} for i, label in QUALITY_CHECKLIST[k]["items"]]}
        for k in keys
    ]


def _quality_order_summary(o: dict) -> dict:
    b = _order_balance(o)
    return {
        "id": o["id"],
        "order_code": o.get("order_code"),
        "plate": o.get("plate"),
        "brand": o.get("brand"),
        "model": o.get("model"),
        "color": o.get("color"),
        "client_name": o.get("client_name"),
        "client_phone": o.get("client_phone"),
        "status": o.get("status"),
        "services": o.get("services") or [],
        "profile_photo_url": o.get("profile_photo_url"),
        "assigned_technician_name": o.get("assigned_technician_name"),
        "assigned_technician_2_name": o.get("assigned_technician_2_name"),
        "assigned_technicians": o.get("assigned_technicians"),
        "service_completed_at": o.get("service_completed_at"),
        "quality_sent_at": o.get("quality_sent_at"),
        "quality_status": o.get("quality_status"),
        "quality_notes": o.get("quality_notes"),
        "quality_rejections": o.get("quality_rejections") or 0,
        "service_completion_notes": o.get("service_completion_notes"),
        "is_postventa": bool(o.get("is_postventa")),
        "payment_status": _payment_status(o) if b["total"] > 0 else "paid",
        "sections": _quality_sections(o),
        **b,
    }


QUALITY_ROLES = [UserRole.ADMIN, UserRole.CALIDAD, UserRole.COORDINADOR]


@api_router.get("/quality/pending")
async def quality_pending(current_user: dict = Depends(require_roles(QUALITY_ROLES))):
    """Vehículos con instalación terminada esperando control de calidad."""
    cursor = db.orders.find({"status": OrderStatus.EN_CALIDAD.value}, {"_id": 0}).sort("quality_sent_at", 1).limit(200)
    return [_quality_order_summary(o) async for o in cursor]


@api_router.post("/orders/{order_id}/quality-video")
async def upload_quality_video(
    order_id: str,
    file: UploadFile = File(...),
    current_user: dict = Depends(require_roles(QUALITY_ROLES)),
):
    order = await db.orders.find_one({"id": order_id}, {"_id": 0, "id": 1, "status": 1})
    if not order:
        raise HTTPException(status_code=404, detail="Orden no encontrada")
    if order.get("status") != OrderStatus.EN_CALIDAD.value:
        raise HTTPException(status_code=400, detail="La orden no está en control de calidad")
    data = await file.read()
    if not data:
        raise HTTPException(status_code=400, detail="El video está vacío")
    if len(data) > MAX_INSPECTION_VIDEO_BYTES:
        raise HTTPException(status_code=413, detail="El video supera el tamaño máximo (15 MB)")
    now = datetime.now(timezone.utc).isoformat()
    await db.quality_videos.update_one(
        {"order_id": order_id},
        {"$set": {
            "order_id": order_id,
            "data": BsonBinary(data),
            "content_type": file.content_type or "video/webm",
            "size": len(data),
            "uploaded_by": current_user["id"],
            "created_at": now,
        }},
        upsert=True,
    )
    video_url = f"/orders/{order_id}/quality-video"
    await db.orders.update_one({"id": order_id}, {"$set": {"quality_video_url": video_url, "updated_at": now}})
    return {"video_url": video_url, "size": len(data)}


@api_router.get("/orders/{order_id}/quality-video")
async def get_quality_video(order_id: str, current_user: dict = Depends(get_current_user)):
    doc = await db.quality_videos.find_one({"order_id": order_id})
    if not doc:
        raise HTTPException(status_code=404, detail="Esta orden no tiene video de calidad")
    return FastAPIResponse(content=bytes(doc["data"]), media_type=doc.get("content_type") or "video/webm")


class QualityAnswer(BaseModel):
    id: str
    result: str  # ok | no_ok | na
    note: Optional[str] = None


class QualityReview(BaseModel):
    approved: bool
    answers: List[QualityAnswer]
    photos: List[str] = []
    notes: Optional[str] = None
    rating: Optional[int] = None  # calificación 1-5 estrellas


QUALITY_MIN_PHOTOS = 2


@api_router.post("/orders/{order_id}/quality")
async def submit_quality(order_id: str, data: QualityReview, current_user: dict = Depends(require_roles(QUALITY_ROLES))):
    """Guarda el cuestionario de calidad.
    Aprobado → listo para entrega (pagado o pendiente de pago). Rechazado → vuelve a instalación."""
    order = await db.orders.find_one({"id": order_id}, {"_id": 0})
    if not order:
        raise HTTPException(status_code=404, detail="Orden no encontrada")
    if order.get("status") != OrderStatus.EN_CALIDAD.value:
        raise HTTPException(status_code=400, detail="La orden no está en control de calidad")

    sections = _quality_sections(order)
    labels = {i["id"]: (sec["label"], i["label"]) for sec in sections for i in sec["items"]}
    given = {a.id: a for a in data.answers}
    missing = [labels[k][1] for k in labels if k not in given or given[k].result not in ("ok", "no_ok", "na")]
    if missing:
        raise HTTPException(status_code=400, detail=f"Faltan {len(missing)} preguntas del cuestionario por responder")
    failed = [k for k in labels if given[k].result == "no_ok"]
    notes = (data.notes or "").strip()
    if data.rating is None or not 1 <= int(data.rating) <= 5:
        raise HTTPException(status_code=400, detail="Califica la calidad del servicio de 1 a 5 estrellas")
    rating = int(data.rating)

    if data.approved:
        if failed:
            raise HTTPException(status_code=400, detail="No se puede aprobar con puntos 'No cumple'. Devuélvelo a instalación.")
        photos = [p for p in (data.photos or []) if p][:10]
        if len(photos) < QUALITY_MIN_PHOTOS:
            raise HTTPException(status_code=400, detail=f"Toma al menos {QUALITY_MIN_PHOTOS} fotos del vehículo terminado")
        if not order.get("quality_video_url"):
            raise HTTPException(status_code=400, detail="Graba el video de calidad antes de aprobar")
    else:
        if not failed and not notes:
            raise HTTPException(status_code=400, detail="Indica qué debe corregir el técnico (marca 'No cumple' o escribe una observación)")
        photos = [p for p in (data.photos or []) if p][:10]

    now = datetime.now(timezone.utc).isoformat()
    answers = [
        {"id": k, "section": labels[k][0], "label": labels[k][1], "result": given[k].result,
         "note": (given[k].note or "").strip() or None}
        for k in labels
    ]
    b = _order_balance(order)
    paid = b["total"] <= 0 or b["balance"] <= 0.01
    review = {
        "result": "aprobado" if data.approved else "rechazado",
        "rating": rating,
        "notes": notes or None,
        "failed": [{"label": labels[k][1], "note": (given[k].note or "").strip() or None} for k in failed],
        "by_name": current_user["name"],
        "at": now,
    }
    update = {
        "quality_answers": answers,
        "quality_photos": photos,
        "quality_notes": notes or None,
        "quality_rating": rating,
        "quality_reviews": (order.get("quality_reviews") or []) + [review],
        "quality_checked_at": now,
        "quality_by_id": current_user["id"],
        "quality_by_name": current_user["name"],
        "updated_at": now,
    }
    if data.approved:
        new_status = OrderStatus.TERMINADO_PAGADO.value if paid and b["total"] > 0 else OrderStatus.SERVICIO_COMPLETADO.value
        update.update({"status": new_status, "quality_status": "aprobado", "ready_for_delivery": paid})
        action = "CALIDAD_APROBADA"
    else:
        new_status = OrderStatus.EN_PROCESO.value
        update.update({
            "status": new_status, "quality_status": "rechazado",
            "quality_rejections": int(order.get("quality_rejections") or 0) + 1,
            "service_started_at": now,
        })
        action = "CALIDAD_RECHAZADA"

    await db.orders.update_one({"id": order_id}, {"$set": update})
    await log_order_history(
        order_id, action, OrderStatus.EN_CALIDAD.value, new_status,
        current_user["id"], current_user["name"],
        {"failed": [labels[k][1] for k in failed], "photos_count": len(photos), "notes": notes or None,
         "balance": b["balance"]},
    )

    plate, client = order.get("plate"), order.get("client_name")
    if data.approved:
        pay_txt = "" if paid else f" · ⚠ Falta pago de {_cop(b['balance'])}"
        await create_alert(UserRole.COORDINADOR.value, AlertType.LISTO_ENTREGA, "Vehículo listo para entrega",
                           f"{plate} - {client} aprobó calidad{pay_txt}", order_id)
        if not paid:
            await create_alert(UserRole.FACTURACION.value, AlertType.PENDIENTE_FACTURACION, "Vehículo listo para facturación",
                               f"{plate} - {client} aprobó calidad y tiene saldo pendiente de {_cop(b['balance'])}", order_id)
        return {"message": "Calidad aprobada · listo para entrega", "new_status": new_status,
                "paid": paid, "balance": b["balance"]}

    detail = "; ".join(labels[k][1] for k in failed) or notes
    for tech_id in _order_tech_ids(order):
        await db.alerts.insert_one({
            "id": str(uuid.uuid4()), "recipient_id": tech_id,
            "alert_type": AlertType.CALIDAD_RECHAZADA.value,
            "title": "Calidad devolvió el vehículo",
            "message": f"{plate}: corregir {detail}",
            "order_id": order_id, "read": False, "created_at": now,
        })
    await create_alert(UserRole.COORDINADOR.value, AlertType.CALIDAD_RECHAZADA, "Calidad devolvió el vehículo",
                       f"{plate} - {client}: {detail}", order_id)
    return {"message": "Vehículo devuelto a instalación", "new_status": new_status}


# ==================== LISTO PARA ENTREGA · CERTIFICADO DE SALIDA ====================
DELIVERY_ROLES = [UserRole.ADMIN, UserRole.FACTURACION, UserRole.COORDINADOR, UserRole.CALIDAD, UserRole.SEGURIDAD]
CERTIFICATE_ROLES = [UserRole.ADMIN, UserRole.FACTURACION, UserRole.COORDINADOR, UserRole.CALIDAD]


def _certificate_blockers(order: dict) -> List[str]:
    """Razones por las que no se puede emitir el certificado de salida."""
    out = []
    if order.get("status") not in (OrderStatus.SERVICIO_COMPLETADO.value, OrderStatus.TERMINADO_FALTA_PAGO.value,
                                   OrderStatus.TERMINADO_PAGADO.value):
        out.append("El vehículo no está listo para entrega")
    if order.get("quality_required") and order.get("quality_status") != "aprobado":
        out.append("Falta aprobar el control de calidad")
    b = _order_balance(order)
    if b["balance"] > 0.01:
        out.append(f"El cliente no ha pagado: saldo pendiente de {_cop(b['balance'])}")
    return out


async def _next_certificate_number() -> str:
    year = datetime.now(timezone.utc).strftime("%Y")
    counter = await db.counters.find_one_and_update(
        {"id": f"exit_certificate_{year}"}, {"$inc": {"seq": 1}}, upsert=True, return_document=True,
    )
    return f"CS-{year}-{int(counter['seq']):05d}"


@api_router.post("/orders/{order_id}/exit-certificate")
async def issue_exit_certificate(order_id: str, current_user: dict = Depends(require_roles(CERTIFICATE_ROLES))):
    """Emite el certificado de salida (solo pagado y con calidad aprobada) y lo envía al coordinador y al jefe de seguridad."""
    order = await db.orders.find_one({"id": order_id}, {"_id": 0})
    if not order:
        raise HTTPException(status_code=404, detail="Orden no encontrada")
    if order.get("exit_certificate"):
        raise HTTPException(status_code=400, detail=f"Ya tiene certificado de salida {order['exit_certificate'].get('number')}")
    blockers = _certificate_blockers(order)
    if blockers:
        raise HTTPException(status_code=400, detail="No se puede generar el certificado de salida: " + "; ".join(blockers))

    now = datetime.now(timezone.utc).isoformat()
    cert = {
        "number": await _next_certificate_number(),
        "issued_at": now,
        "issued_by_id": current_user["id"],
        "issued_by_name": current_user["name"],
    }
    update = {
        "exit_certificate": cert,
        "release_authorized": True,
        "release_authorized_at": now,
        "release_authorized_by": current_user["id"],
        "release_authorized_by_name": current_user["name"],
        "ready_for_delivery": True,
        "updated_at": now,
    }
    if order.get("status") != OrderStatus.TERMINADO_PAGADO.value:
        update["status"] = OrderStatus.TERMINADO_PAGADO.value
    await db.orders.update_one({"id": order_id}, {"$set": update})
    order.update(update)
    await log_order_history(
        order_id, "CERTIFICADO_SALIDA", order.get("status", ""), update.get("status", order.get("status", "")),
        current_user["id"], current_user["name"], {"number": cert["number"]},
    )

    # Envío al coordinador y al jefe de seguridad (alerta + correo con el PDF)
    msg = f"Certificado {cert['number']} · {order.get('plate')} - {order.get('client_name')} puede salir"
    recipients = []
    for role in (UserRole.COORDINADOR.value, UserRole.SEGURIDAD.value):
        await create_alert(role, AlertType.CERTIFICADO_SALIDA, "Certificado de salida emitido", msg, order_id)
        recipients += [u for u in await db.users.find({"role": role}, {"_id": 0, "email": 1, "name": 1, "role": 1}).to_list(50)
                       if u.get("email")]
    sent_to = []
    if RESEND_API_KEY and recipients:
        pdf_bytes = await asyncio.to_thread(build_exit_certificate, order)
        html = f"""
<div style="font-family:Arial,sans-serif;max-width:600px;margin:0 auto;color:#222;">
  <div style="background:#1e1e32;color:#fff;padding:16px 20px;"><h2 style="margin:0;">Certificado de salida {cert['number']}</h2></div>
  <div style="padding:20px;">
    <p>El vehículo está autorizado para salir: pagado y con control de calidad aprobado.</p>
    <p><b>Placa:</b> {order.get('plate')}<br><b>Vehículo:</b> {order.get('brand','')} {order.get('model','')}<br>
       <b>Cliente:</b> {order.get('client_name')}<br><b>Orden:</b> {order.get('order_code','')}<br>
       <b>Emitido por:</b> {current_user['name']}</p>
    <p>Adjuntamos el certificado en PDF.</p>
  </div>
</div>""".strip()
        for u in recipients:
            res = await _send_email_with_attachments(
                u["email"], f"Certificado de salida {cert['number']} - {order.get('plate')}", html,
                [_pdf_attachment(f"certificado_salida_{cert['number']}.pdf", pdf_bytes)],
            )
            if res:
                sent_to.append(u["email"])
    await db.orders.update_one({"id": order_id}, {"$set": {"exit_certificate.sent_to": sent_to}})
    return {"message": "Certificado de salida emitido", "certificate": {**cert, "sent_to": sent_to},
            "notified_roles": ["coordinador", "seguridad"]}


@api_router.get("/orders/{order_id}/exit-certificate.pdf")
async def download_exit_certificate(order_id: str, current_user: dict = Depends(require_roles(DELIVERY_ROLES))):
    order = await db.orders.find_one({"id": order_id}, {"_id": 0})
    if not order:
        raise HTTPException(status_code=404, detail="Orden no encontrada")
    if not order.get("exit_certificate"):
        raise HTTPException(status_code=404, detail="Esta orden no tiene certificado de salida")
    pdf_bytes = await asyncio.to_thread(build_exit_certificate, order)
    number = order["exit_certificate"].get("number", "certificado")
    return FastAPIResponse(content=pdf_bytes, media_type="application/pdf",
                           headers={"Content-Disposition": f'attachment; filename="certificado_salida_{number}.pdf"'})


@api_router.post("/orders/{order_id}/security-exit")
async def register_security_exit(
    order_id: str,
    current_user: dict = Depends(require_roles([UserRole.ADMIN, UserRole.SEGURIDAD, UserRole.COORDINADOR])),
):
    """El jefe de seguridad confirma en portería la salida con certificado."""
    order = await db.orders.find_one({"id": order_id}, {"_id": 0})
    if not order:
        raise HTTPException(status_code=404, detail="Orden no encontrada")
    if not order.get("exit_certificate"):
        raise HTTPException(status_code=400, detail="El vehículo no tiene certificado de salida: no puede salir")
    if order.get("security_exit_at"):
        raise HTTPException(status_code=400, detail="La salida ya fue registrada")
    now = datetime.now(timezone.utc).isoformat()
    await db.orders.update_one({"id": order_id}, {"$set": {
        "security_exit_at": now,
        "security_exit_by_id": current_user["id"],
        "security_exit_by_name": current_user["name"],
        "updated_at": now,
    }})
    await log_order_history(order_id, "SALIDA_PORTERIA", order.get("status", ""), order.get("status", ""),
                            current_user["id"], current_user["name"],
                            {"certificate": order["exit_certificate"].get("number")})
    return {"message": "Salida registrada en portería", "security_exit_at": now}


# ==================== HISTORIAL DEL TÉCNICO · COBROS (LIQUIDACIONES) ====================
FINISHED_FOR_TECH = [
    OrderStatus.EN_CALIDAD.value, OrderStatus.SERVICIO_COMPLETADO.value,
    OrderStatus.TERMINADO_FALTA_PAGO.value, OrderStatus.TERMINADO_PAGADO.value, OrderStatus.ENTREGADO.value,
]
CHARGE_STATUSES = ["pendiente", "aprobado", "rechazado", "pagado"]


def _quality_summary(o: dict) -> dict:
    """Etiqueta de calidad del servicio: pendiente | aprobado | rechazado | sin_revision (órdenes anteriores)."""
    status = o.get("quality_status")
    if o.get("status") == OrderStatus.EN_CALIDAD.value:
        status = "pendiente"
    elif not status:
        status = "sin_revision"
    return {
        "quality_status": status,
        "quality_rating": o.get("quality_rating"),
        "quality_notes": o.get("quality_notes"),
        "quality_by_name": o.get("quality_by_name"),
        "quality_checked_at": o.get("quality_checked_at"),
        "quality_reviews": o.get("quality_reviews") or [],
    }


def _tech_service_names(o: dict) -> List[str]:
    installed = o.get("installed_services") or []
    if installed:
        return [x.get("name") for x in installed if x.get("name")]
    return [_service_label(s) for s in (o.get("services") or [])]


# ==================== PRIORIZAR: ORDEN DE LA COLA DE CADA TÉCNICO ====================
# Por defecto cada técnico atiende por orden de llegada; el coordinador puede fijar otro orden (queue_ranks).
QUEUE_STATUSES = [OrderStatus.EN_CORTE.value, OrderStatus.ASIGNADO.value, OrderStatus.EN_PROCESO.value]


def _arrival(o: dict) -> str:
    return o.get("ingreso_at") or o.get("created_at") or ""


def _queue_key(o: dict, tech_id: str):
    rank = (o.get("queue_ranks") or {}).get(tech_id)
    return (0 if rank is not None else 1, rank if rank is not None else 0, _arrival(o))


def _tech_query(tech_id: str) -> dict:
    return {"$or": [{"assigned_technician_id": tech_id}, {"assigned_technician_2_id": tech_id},
                    {"assigned_technicians.id": tech_id}]}


@api_router.get("/coordinator/summary")
async def coordinator_summary(current_user: dict = Depends(require_roles([UserRole.ADMIN, UserRole.COORDINADOR]))):
    """Resumen liviano para el inicio del coordinador: solo conteos de cada paso del flujo y lo que más lleva esperando.
    Todas las consultas van en paralelo para que cargue rápido."""
    today = get_colombia_time().strftime("%Y-%m-%d")
    day_start, day_end = range_bounds(today, today)
    released = [OrderStatus.SERVICIO_COMPLETADO.value, OrderStatus.TERMINADO_FALTA_PAGO.value, OrderStatus.TERMINADO_PAGADO.value]
    real = {"is_test": {"$ne": True}}
    q = {
        "citas_hoy": db.orders.count_documents({"date": today, "status": {"$ne": OrderStatus.DESISTIMIENTO.value}, **real}),
        "por_ingresar_hoy": db.orders.count_documents({"date": today, "status": OrderStatus.AGENDADO.value, **real}),
        "clientes_bot": db.callbell_leads.count_documents({"status": "pendiente", "form_since": CALLBELL_LEADS_SINCE.isoformat()}),
        "por_asignar": db.orders.count_documents({"status": OrderStatus.EN_REVISION.value, **real}),
        "en_corte": db.orders.count_documents({"status": OrderStatus.EN_CORTE.value, **real}),
        "por_instalar": db.orders.count_documents({"status": OrderStatus.ASIGNADO.value, **real}),
        "en_instalacion": db.orders.count_documents({"status": OrderStatus.EN_PROCESO.value, **real}),
        "en_calidad": db.orders.count_documents({"status": OrderStatus.EN_CALIDAD.value, **real}),
        "ppf_por_aprobar": db.ppf_cut_requests.count_documents({"status": "pendiente"}),
        "listos_entrega": db.orders.count_documents({"status": {"$in": released}, "delivered_at": {"$in": [None]}, **real}),
        "entregados_hoy": db.orders.count_documents({"delivered_at": {"$gte": day_start, "$lt": day_end}, **real}),
    }
    waiting_q = db.orders.find(
        {"status": OrderStatus.EN_REVISION.value, **real},
        {"_id": 0, "id": 1, "plate": 1, "brand": 1, "model": 1, "ingreso_at": 1, "is_priority": 1},
    ).sort("ingreso_at", 1).limit(5).to_list(5)
    *values, waiting = await asyncio.gather(*q.values(), waiting_q)
    counts = dict(zip(q.keys(), values))
    return {"date": today, "counts": counts, "waiting": waiting,
            "updated_at": datetime.now(timezone.utc).isoformat()}


@api_router.get("/coordinator/queues")
async def coordinator_queues(current_user: dict = Depends(require_roles([UserRole.ADMIN, UserRole.COORDINADOR]))):
    """Cola de cada técnico: sus vehículos en Corte, Por instalar y En instalación, en el orden en que los atiende."""
    techs = await db.users.find({"role": UserRole.TECNICO.value, "is_active": {"$ne": False}},
                                {"_id": 0, "id": 1, "name": 1}).sort("name", 1).to_list(300)
    orders = await db.orders.find({"status": {"$in": QUEUE_STATUSES}}, {
        "_id": 0, "id": 1, "order_code": 1, "plate": 1, "brand": 1, "model": 1, "client_name": 1, "status": 1,
        "cutting_status": 1, "tech_measurements.confirmed_at": 1, "ingreso_at": 1, "created_at": 1, "date": 1,
        "scheduled_time": 1, "services": 1, "is_priority": 1, "is_test": 1, "queue_ranks": 1, "queue_updated_by_name": 1,
        "assigned_technician_id": 1, "assigned_technician_2_id": 1, "assigned_technicians": 1, "profile_photo_url": 1,
    }).to_list(2000)
    out = []
    for t in techs:
        mine = sorted([o for o in orders if t["id"] in _order_tech_ids(o)], key=lambda o: _queue_key(o, t["id"]))
        items = [{
            "id": o["id"], "order_code": o.get("order_code"), "plate": o.get("plate"), "brand": o.get("brand"),
            "model": o.get("model"), "client_name": o.get("client_name"), "status": o["status"],
            "cutting_status": o.get("cutting_status"), "measured": bool((o.get("tech_measurements") or {}).get("confirmed_at")),
            "arrival": _arrival(o), "date": o.get("date"), "scheduled_time": o.get("scheduled_time"),
            "services": [s.get("description") or s.get("service") for s in o.get("services") or [] if isinstance(s, dict)],
            "is_priority": bool(o.get("is_priority")), "is_test": bool(o.get("is_test")),
            "rank": (o.get("queue_ranks") or {}).get(t["id"]),
            "partners": [x.get("name") for x in _order_techs(o) if x.get("id") != t["id"] and x.get("name")],
        } for o in mine]
        out.append({"id": t["id"], "name": t["name"], "mode": "prioridad" if any(i["rank"] is not None for i in items) else "llegada",
                    "orders": items})
    return out


class QueueOrder(BaseModel):
    order_ids: List[str]


@api_router.put("/coordinator/queues/{tech_id}")
async def set_technician_queue(tech_id: str, data: QueueOrder,
                               current_user: dict = Depends(require_roles([UserRole.ADMIN, UserRole.COORDINADOR]))):
    """Fija el orden en que el técnico atiende sus vehículos (la posición 1 va primero)."""
    tech = await db.users.find_one({"id": tech_id, "role": UserRole.TECNICO.value}, {"_id": 0, "id": 1, "name": 1})
    if not tech:
        raise HTTPException(status_code=404, detail="Técnico no encontrado")
    ids = list(dict.fromkeys(i for i in data.order_ids if i))
    active = {o["id"] async for o in db.orders.find({"status": {"$in": QUEUE_STATUSES}, **_tech_query(tech_id)}, {"_id": 0, "id": 1})}
    bad = [i for i in ids if i not in active]
    if bad:
        raise HTTPException(status_code=400, detail="Hay vehículos que ya no están en la cola de este técnico. Actualiza y vuelve a intentar")
    now = datetime.now(timezone.utc).isoformat()
    for pos, oid in enumerate(ids, 1):
        await db.orders.update_one({"id": oid}, {"$set": {f"queue_ranks.{tech_id}": pos, "queue_updated_at": now,
                                                          "queue_updated_by_name": current_user.get("name")}})
    rest = list(active - set(ids))
    if rest:
        await db.orders.update_many({"id": {"$in": rest}}, {"$unset": {f"queue_ranks.{tech_id}": ""}})
    await db.alerts.insert_one({"id": str(uuid.uuid4()), "recipient_id": tech_id, "alert_type": AlertType.SERVICIO_ASIGNADO.value,
                                "title": "Cambió el orden de tus servicios",
                                "message": f"{current_user.get('name')} priorizó tu cola. Revisa Mis Servicios: atiende primero el #1.",
                                "read": False, "created_at": now})
    return {"message": f"Cola de {tech['name']} priorizada", "mode": "prioridad"}


@api_router.delete("/coordinator/queues/{tech_id}")
async def reset_technician_queue(tech_id: str, current_user: dict = Depends(require_roles([UserRole.ADMIN, UserRole.COORDINADOR]))):
    """Vuelve la cola del técnico al orden de llegada."""
    tech = await db.users.find_one({"id": tech_id, "role": UserRole.TECNICO.value}, {"_id": 0, "name": 1})
    if not tech:
        raise HTTPException(status_code=404, detail="Técnico no encontrado")
    await db.orders.update_many({f"queue_ranks.{tech_id}": {"$exists": True}}, {"$unset": {f"queue_ranks.{tech_id}": ""}})
    return {"message": f"La cola de {tech['name']} va por orden de llegada", "mode": "llegada"}


@api_router.get("/technician/history")
async def technician_history(current_user: dict = Depends(require_roles([UserRole.ADMIN, UserRole.TECNICO]))):
    """Servicios terminados del técnico, con su etiqueta de calidad y el estado del cobro."""
    uid = current_user["id"]
    cursor = db.orders.find(
        {"status": {"$in": FINISHED_FOR_TECH},
         "$or": [{"assigned_technician_id": uid}, {"assigned_technician_2_id": uid}, {"assigned_technicians.id": uid}]},
        {"_id": 0, "quality_photos": 0, "service_completion_photos": 0, "inspection_photos": 0, "signature_url": 0},
    ).sort("service_completed_at", -1).limit(200)
    orders = [o async for o in cursor]
    charges = {c["order_id"]: c async for c in db.technician_charges.find(
        {"technician_id": uid, "order_id": {"$in": [o["id"] for o in orders]}}, {"_id": 0})}
    return [{
        "id": o["id"],
        "order_code": o.get("order_code"),
        "plate": o.get("plate"),
        "brand": o.get("brand"),
        "model": o.get("model"),
        "client_name": o.get("client_name"),
        "status": o.get("status"),
        "profile_photo_url": o.get("profile_photo_url"),
        "service_started_at": o.get("service_started_at"),
        "service_completed_at": o.get("service_completed_at"),
        "installed_services": _tech_service_names(o),
        "role": "principal" if o.get("assigned_technician_id") == uid else "apoyo",
        "partner_name": _partners_of(o, uid),
        "charge": charges.get(o["id"]),
        **_quality_summary(o),
    } for o in orders]


def _installed_service_items(o: dict) -> List[tuple]:
    """(índice, servicio) de lo que se marcó como instalado (o todos, en órdenes anteriores)."""
    services = o.get("services") or []
    installed = o.get("installed_services") or []
    picked = [(x["index"], services[x["index"]]) for x in installed
              if isinstance(x.get("index"), int) and 0 <= x["index"] < len(services) and isinstance(services[x["index"]], dict)]
    return picked or [(i, s) for i, s in enumerate(services) if isinstance(s, dict)]


class TechnicianChargeOptions(BaseModel):
    vehicle_type: str = "automovil"            # automovil | camioneta
    tesla_roof: Optional[str] = None           # medio | completo
    removals: Optional[List[str]] = None       # completo | laterales | panoramico
    # Lo que instaló este técnico (None = todo): {índice del servicio: [vidrios]} y otros servicios por índice
    pieces: Optional[Dict[str, List[str]]] = None
    services: Optional[List[int]] = None


class TechnicianChargeQuote(TechnicianChargeOptions):
    order_id: str


class TechnicianChargeCreate(TechnicianChargeOptions):
    order_id: str
    other_amount: Optional[float] = None       # valor de servicios sin tarifa (accesorios, detailing...)
    amount: Optional[float] = None             # ignorado: el valor sale de la tabla de tarifas
    notes: Optional[str] = None


def _charge_tariff(order: dict, data: TechnicianChargeOptions) -> dict:
    return compute_installer_charge(
        _installed_service_items(order), brand=order.get("brand"), vehicle_type=data.vehicle_type,
        tesla_roof=data.tesla_roof, removals=data.removals,
        pieces=data.pieces, services=data.services,
    )


async def _claims_taken_by_others(order_id: str, technician_id: str) -> Dict[str, str]:
    """Piezas/servicios que ya cobró el otro técnico de la orden (cobros no rechazados): {claim: técnico}."""
    taken: Dict[str, str] = {}
    async for c in db.technician_charges.find(
            {"order_id": order_id, "technician_id": {"$ne": technician_id}, "status": {"$ne": "rechazado"}}, {"_id": 0}):
        for claim in (c.get("tariff") or {}).get("claims") or []:
            taken[claim] = c.get("technician_name") or "otro técnico"
    return taken


@api_router.get("/technician-rates")
async def technician_rates(current_user: dict = Depends(require_roles(
        [UserRole.ADMIN, UserRole.LIQUIDACIONES, UserRole.TECNICO, UserRole.COORDINADOR]))):
    """Tablas de pago a instaladores y a asesores 2026."""
    return rates_table()


@api_router.post("/technician-charges/quote")
async def quote_technician_charge(data: TechnicianChargeQuote, current_user: dict = Depends(require_roles(
        [UserRole.ADMIN, UserRole.LIQUIDACIONES, UserRole.TECNICO]))):
    """Valor que le corresponde al técnico según la tabla de tarifas (antes de enviar el cobro)."""
    order = await db.orders.find_one({"id": data.order_id}, {"_id": 0})
    if not order:
        raise HTTPException(status_code=404, detail="Orden no encontrada")
    if current_user["role"] == UserRole.TECNICO.value and current_user["id"] not in _order_tech_ids(order):
        raise HTTPException(status_code=403, detail="Este servicio no está asignado a ti")
    tariff = _charge_tariff(order, data)
    tariff["taken"] = await _claims_taken_by_others(order["id"], current_user["id"])
    return tariff


@api_router.post("/technician-charges")
async def create_technician_charge(data: TechnicianChargeCreate, current_user: dict = Depends(require_roles([UserRole.TECNICO]))):
    """El técnico cobra un servicio terminado: queda pendiente de aprobación por Liquidaciones."""
    order = await db.orders.find_one({"id": data.order_id}, {"_id": 0})
    if not order:
        raise HTTPException(status_code=404, detail="Orden no encontrada")
    uid = current_user["id"]
    if uid not in _order_tech_ids(order):
        raise HTTPException(status_code=403, detail="Este servicio no está asignado a ti")
    if order.get("status") not in FINISHED_FOR_TECH:
        raise HTTPException(status_code=400, detail="Solo puedes cobrar servicios terminados")
    # El valor sale de la tabla de pago a instaladores; solo los servicios sin tarifa llevan valor manual
    tariff = _charge_tariff(order, data)
    # Dos técnicos en el mismo carro: cada uno cobra solo lo que instaló, sin repetir lo del otro
    taken = await _claims_taken_by_others(order["id"], uid)
    repeated = [c for c in tariff["claims"] if c in taken]
    if repeated:
        names = ", ".join(claim_label(c, tariff["units"]) for c in repeated)
        raise HTTPException(status_code=409, detail=f"Ya lo cobró {taken[repeated[0]]}: {names}. Cobra solo lo que instalaste tú.")
    other_amount = round(float(data.other_amount or 0), 2) if tariff["without_rate"] else 0
    if other_amount < 0:
        raise HTTPException(status_code=400, detail="El valor de los servicios sin tarifa no puede ser negativo")
    if tariff["without_rate"] and other_amount > 0 and not (data.notes or "").strip():
        raise HTTPException(status_code=400, detail="Explica en la nota el valor de los servicios sin tarifa")
    amount = round(tariff["total"] + other_amount, 2)
    if amount <= 0:
        raise HTTPException(status_code=400, detail="Este servicio no tiene tarifa: escribe el valor y explica en la nota")
    existing = await db.technician_charges.find_one({"order_id": order["id"], "technician_id": uid}, {"_id": 0})
    if existing and existing.get("status") != "rechazado":
        raise HTTPException(status_code=400, detail="Ya enviaste el cobro de este servicio")

    now = datetime.now(timezone.utc).isoformat()
    charge = {
        "id": existing["id"] if existing else str(uuid.uuid4()),
        "order_id": order["id"],
        "order_code": order.get("order_code"),
        "plate": order.get("plate"),
        "brand": order.get("brand"),
        "model": order.get("model"),
        "client_name": order.get("client_name"),
        "technician_id": uid,
        "technician_name": current_user["name"],
        "technician_role": "principal" if order.get("assigned_technician_id") == uid else "apoyo",
        "services": _tech_service_names(order),
        "amount": amount,
        "tariff": tariff,
        "other_amount": other_amount or None,
        "partner_name": _partners_of(order, uid),
        "notes": (data.notes or "").strip() or None,
        "status": "pendiente",
        "created_at": now,
        "previous_rejection": ({"notes": existing.get("review_notes"), "by_name": existing.get("reviewed_by_name")}
                               if existing else None),
        "reviewed_at": None, "reviewed_by_name": None, "review_notes": None, "approved_amount": None,
        "paid_at": None, "paid_by_name": None, "payment_reference": None,
    }
    await db.technician_charges.replace_one({"id": charge["id"]}, charge, upsert=True)
    await create_alert(UserRole.LIQUIDACIONES.value, AlertType.COBRO_TECNICO, "Nuevo cobro de técnico",
                       f"{current_user['name']} cobra {_cop(amount)} por {order.get('plate')}", order["id"])
    charge.pop("_id", None)
    return {"message": "Cobro enviado a liquidaciones", "charge": charge}


LIQUIDATION_ROLES = [UserRole.ADMIN, UserRole.LIQUIDACIONES]


@api_router.get("/technician-charges")
async def list_technician_charges(
    status: Optional[str] = None,
    current_user: dict = Depends(require_roles([UserRole.ADMIN, UserRole.LIQUIDACIONES, UserRole.TECNICO])),
):
    query: Dict[str, Any] = {}
    if status in CHARGE_STATUSES:
        query["status"] = status
    if current_user["role"] == UserRole.TECNICO.value:
        query["technician_id"] = current_user["id"]
    charges = await db.technician_charges.find(query, {"_id": 0}).sort("created_at", -1).to_list(500)
    # Etiqueta de calidad actual de cada orden
    orders = {o["id"]: o async for o in db.orders.find(
        {"id": {"$in": list({c["order_id"] for c in charges})}},
        {"_id": 0, "id": 1, "status": 1, "quality_status": 1, "quality_rating": 1, "quality_notes": 1,
         "quality_by_name": 1, "quality_checked_at": 1, "quality_reviews": 1, "service_completed_at": 1,
         "profile_photo_url": 1})}
    out = []
    for c in charges:
        o = orders.get(c["order_id"]) or {}
        out.append({**c, "order_status": o.get("status"), "service_completed_at": o.get("service_completed_at"),
                    "profile_photo_url": o.get("profile_photo_url"), **(_quality_summary(o) if o else {})})
    return out


class TechnicianChargeReview(BaseModel):
    approved: bool
    amount: Optional[float] = None  # valor aprobado (si cambia el pedido)
    notes: Optional[str] = None


async def _alert_technician(charge: dict, title: str, message: str):
    await db.alerts.insert_one({
        "id": str(uuid.uuid4()), "recipient_id": charge["technician_id"],
        "alert_type": AlertType.COBRO_REVISADO.value, "title": title, "message": message,
        "order_id": charge["order_id"], "read": False, "created_at": datetime.now(timezone.utc).isoformat(),
    })


@api_router.put("/technician-charges/{charge_id}/review")
async def review_technician_charge(charge_id: str, data: TechnicianChargeReview,
                                   current_user: dict = Depends(require_roles(LIQUIDATION_ROLES))):
    charge = await db.technician_charges.find_one({"id": charge_id}, {"_id": 0})
    if not charge:
        raise HTTPException(status_code=404, detail="Cobro no encontrado")
    if charge["status"] != "pendiente":
        raise HTTPException(status_code=400, detail="Este cobro ya fue revisado")
    notes = (data.notes or "").strip() or None
    now = datetime.now(timezone.utc).isoformat()
    if data.approved:
        amount = round(float(data.amount if data.amount is not None else charge["amount"]), 2)
        if amount <= 0:
            raise HTTPException(status_code=400, detail="El valor aprobado debe ser mayor a 0")
        upd = {"status": "aprobado", "approved_amount": amount}
        msg = f"{charge['plate']}: cobro aprobado por {_cop(amount)}" + (f" · {notes}" if notes else "")
    else:
        if not notes:
            raise HTTPException(status_code=400, detail="Escribe el motivo del rechazo")
        upd = {"status": "rechazado", "approved_amount": None}
        msg = f"{charge['plate']}: cobro rechazado · {notes}"
    upd.update({"reviewed_at": now, "reviewed_by_id": current_user["id"], "reviewed_by_name": current_user["name"],
                "review_notes": notes})
    await db.technician_charges.update_one({"id": charge_id}, {"$set": upd})
    await _alert_technician(charge, "Cobro aprobado" if data.approved else "Cobro rechazado", msg)
    return {"message": "Cobro aprobado" if data.approved else "Cobro rechazado", "charge": {**charge, **upd}}


class TechnicianChargePay(BaseModel):
    reference: Optional[str] = None


@api_router.put("/technician-charges/{charge_id}/pay")
async def pay_technician_charge(charge_id: str, data: TechnicianChargePay,
                                current_user: dict = Depends(require_roles(LIQUIDATION_ROLES))):
    charge = await db.technician_charges.find_one({"id": charge_id}, {"_id": 0})
    if not charge:
        raise HTTPException(status_code=404, detail="Cobro no encontrado")
    if charge["status"] != "aprobado":
        raise HTTPException(status_code=400, detail="Solo se pagan cobros aprobados")
    now = datetime.now(timezone.utc).isoformat()
    upd = {"status": "pagado", "paid_at": now, "paid_by_id": current_user["id"], "paid_by_name": current_user["name"],
           "payment_reference": (data.reference or "").strip() or None}
    await db.technician_charges.update_one({"id": charge_id}, {"$set": upd})
    await _alert_technician(charge, "Cobro pagado", f"{charge['plate']}: te pagaron {_cop(charge.get('approved_amount'))}")
    return {"message": "Cobro marcado como pagado", "charge": {**charge, **upd}}


# ===================== Liquidación de asesores (comisión del check-in) =====================
ADVISOR_ORDER_EXCLUDED = [OrderStatus.AGENDADO.value, OrderStatus.DESISTIMIENTO.value]


def _advisor_commission_row(o: dict, rec: Optional[dict]) -> dict:
    """La comisión del asesor por una orden: calculada en vivo mientras está por revisar; congelada al aprobarla."""
    live = compute_advisor_commission(o)
    rec = rec or {}
    status = rec.get("status") or "por_cobrar"  # el asesor aún no la ha cobrado
    commission = rec.get("commission") if status in ("aprobado", "pagado") and rec.get("commission") else live
    return {
        "id": o["id"],
        "order_id": o["id"],
        "order_code": o.get("order_code"),
        "plate": o.get("plate"),
        "brand": o.get("brand"),
        "model": o.get("model"),
        "client_name": o.get("client_name"),
        "order_status": o.get("status"),
        "ingreso_at": o.get("ingreso_at"),
        "profile_photo_url": o.get("profile_photo_url"),
        "advisor_id": o.get("checkin_by_id"),
        "advisor_name": o.get("checkin_by_name"),
        "services": [_service_label(s) for s in (o.get("services") or []) if isinstance(s, dict)],
        "order_total": float(o.get("final_value") or o.get("negotiated_value") or 0),
        "payment_status": _payment_status(o),
        "commission": commission,
        "amount": commission["total"],
        "status": status,
        "approved_amount": rec.get("approved_amount"),
        "reviewed_at": rec.get("reviewed_at"), "reviewed_by_name": rec.get("reviewed_by_name"),
        "review_notes": rec.get("review_notes"),
        "paid_at": rec.get("paid_at"), "paid_by_name": rec.get("paid_by_name"),
        "payment_reference": rec.get("payment_reference"),
        "requested_at": rec.get("requested_at"),
    }


async def _alert_advisor(order_id: str, advisor_id: Optional[str], title: str, message: str):
    if not advisor_id:
        return
    await db.alerts.insert_one({
        "id": str(uuid.uuid4()), "recipient_id": advisor_id, "alert_type": AlertType.COBRO_REVISADO.value,
        "title": title, "message": message, "order_id": order_id, "read": False,
        "created_at": datetime.now(timezone.utc).isoformat(),
    })


@api_router.get("/advisor-commissions")
async def list_advisor_commissions(
    status: Optional[str] = None,
    current_user: dict = Depends(require_roles(LIQUIDATION_ROLES)),
):
    """Comisiones de los asesores por cada check-in que hicieron (tabla de pago a asesores)."""
    orders = await db.orders.find(
        {"checkin_by_id": {"$nin": [None, ""]}, "is_postventa": {"$ne": True},
         "status": {"$nin": ADVISOR_ORDER_EXCLUDED}},
        {"_id": 0, "inspection_photos": 0, "service_completion_photos": 0, "quality_photos": 0, "signature_url": 0},
    ).sort("ingreso_at", -1).to_list(1000)
    recs = {r["order_id"]: r async for r in db.advisor_commissions.find(
        {"order_id": {"$in": [o["id"] for o in orders]}}, {"_id": 0})}
    rows = [_advisor_commission_row(o, recs.get(o["id"])) for o in orders]
    if status in CHARGE_STATUSES:
        rows = [r for r in rows if r["status"] == status]
    return rows


@api_router.get("/advisor-commissions/mine")
async def my_advisor_commissions(current_user: dict = Depends(require_roles([UserRole.ASESOR, UserRole.ADMIN]))):
    """Comisiones del asesor por los check-in que hizo."""
    orders = await db.orders.find(
        {"checkin_by_id": current_user["id"], "is_postventa": {"$ne": True}, "status": {"$nin": ADVISOR_ORDER_EXCLUDED}},
        {"_id": 0, "inspection_photos": 0, "service_completion_photos": 0, "quality_photos": 0, "signature_url": 0},
    ).sort("ingreso_at", -1).to_list(500)
    recs = {r["order_id"]: r async for r in db.advisor_commissions.find(
        {"order_id": {"$in": [o["id"] for o in orders]}}, {"_id": 0})}
    return [_advisor_commission_row(o, recs.get(o["id"])) for o in orders]


@api_router.post("/advisor-commissions/{order_id}/request")
async def request_advisor_commission(order_id: str, current_user: dict = Depends(require_roles([UserRole.ASESOR, UserRole.ADMIN]))):
    """El asesor cobra la comisión de un check-in suyo: pasa a 'Por revisar' en Liquidaciones."""
    o = await db.orders.find_one({"id": order_id}, {"_id": 0})
    if not o or o.get("checkin_by_id") != current_user["id"]:
        raise HTTPException(status_code=403, detail="Este check-in no lo hiciste tú")
    if o.get("is_postventa") or o.get("status") in ADVISOR_ORDER_EXCLUDED:
        raise HTTPException(status_code=400, detail="Esta orden no genera comisión")
    rec = await db.advisor_commissions.find_one({"order_id": order_id}, {"_id": 0})
    if rec and rec.get("status") not in (None, "por_cobrar", "rechazado"):
        raise HTTPException(status_code=400, detail="Ya cobraste esta comisión")
    commission = compute_advisor_commission(o)
    if commission["total"] <= 0:
        raise HTTPException(status_code=400, detail="Esta venta no tiene comisión en la tabla de asesores")
    now = datetime.now(timezone.utc).isoformat()
    await db.advisor_commissions.update_one({"order_id": order_id}, {"$set": {
        "order_id": order_id, "advisor_id": current_user["id"], "advisor_name": current_user["name"],
        "status": "pendiente", "requested_at": now, "requested_amount": commission["total"],
        "approved_amount": None, "commission": None,
        "previous_rejection": ({"notes": rec.get("review_notes"), "by_name": rec.get("reviewed_by_name")}
                               if rec and rec.get("status") == "rechazado" else None),
        "review_notes": None, "reviewed_at": None, "reviewed_by_name": None,
    }}, upsert=True)
    await create_alert(UserRole.LIQUIDACIONES.value, AlertType.COMISION_ASESOR, "Nueva comisión de asesor",
                       f"{current_user['name']} cobra {_cop(commission['total'])} por {o.get('plate')}", order_id)
    return {"message": "Comisión enviada a liquidaciones", "amount": commission["total"]}


class AdvisorCommissionReview(BaseModel):
    approved: bool
    amount: Optional[float] = None
    notes: Optional[str] = None


async def _advisor_commission_order(order_id: str) -> tuple:
    o = await db.orders.find_one({"id": order_id}, {"_id": 0})
    if not o or not o.get("checkin_by_id"):
        raise HTTPException(status_code=404, detail="Orden sin asesor de check-in")
    rec = await db.advisor_commissions.find_one({"order_id": order_id}, {"_id": 0})
    return o, rec


@api_router.put("/advisor-commissions/{order_id}/review")
async def review_advisor_commission(order_id: str, data: AdvisorCommissionReview,
                                    current_user: dict = Depends(require_roles(LIQUIDATION_ROLES))):
    o, rec = await _advisor_commission_order(order_id)
    if not rec or rec.get("status") != "pendiente":
        raise HTTPException(status_code=400, detail="Solo se revisan comisiones que el asesor ya cobró")
    notes = (data.notes or "").strip() or None
    commission = compute_advisor_commission(o)
    now = datetime.now(timezone.utc).isoformat()
    upd = {"order_id": order_id, "advisor_id": o.get("checkin_by_id"), "advisor_name": o.get("checkin_by_name"),
           "reviewed_at": now, "reviewed_by_id": current_user["id"], "reviewed_by_name": current_user["name"],
           "review_notes": notes}
    if data.approved:
        amount = round(float(data.amount if data.amount is not None else commission["total"]), 2)
        if amount <= 0:
            raise HTTPException(status_code=400, detail="El valor aprobado debe ser mayor a 0")
        upd.update({"status": "aprobado", "approved_amount": amount, "commission": commission})
    else:
        if not notes:
            raise HTTPException(status_code=400, detail="Escribe el motivo del rechazo")
        upd.update({"status": "rechazado", "approved_amount": None, "commission": None})
    await db.advisor_commissions.update_one({"order_id": order_id}, {"$set": upd}, upsert=True)
    await _alert_advisor(order_id, o.get("checkin_by_id"),
                         "Comisión aprobada" if data.approved else "Comisión rechazada",
                         f"{o.get('plate')}: " + (f"aprobada por {_cop(upd['approved_amount'])}" if data.approved else f"rechazada · {notes}"))
    return {"message": "Comisión aprobada" if data.approved else "Comisión rechazada"}


@api_router.put("/advisor-commissions/{order_id}/reopen")
async def reopen_advisor_commission(order_id: str, current_user: dict = Depends(require_roles(LIQUIDATION_ROLES))):
    """Devuelve una comisión rechazada a 'Por revisar'."""
    _, rec = await _advisor_commission_order(order_id)
    if not rec or rec.get("status") != "rechazado":
        raise HTTPException(status_code=400, detail="Solo se reabren comisiones rechazadas")
    await db.advisor_commissions.update_one({"order_id": order_id}, {"$set": {"status": "pendiente"}})
    return {"message": "Comisión devuelta a por revisar"}


@api_router.put("/advisor-commissions/{order_id}/pay")
async def pay_advisor_commission(order_id: str, data: TechnicianChargePay,
                                 current_user: dict = Depends(require_roles(LIQUIDATION_ROLES))):
    o, rec = await _advisor_commission_order(order_id)
    if not rec or rec.get("status") != "aprobado":
        raise HTTPException(status_code=400, detail="Solo se pagan comisiones aprobadas")
    now = datetime.now(timezone.utc).isoformat()
    await db.advisor_commissions.update_one({"order_id": order_id}, {"$set": {
        "status": "pagado", "paid_at": now, "paid_by_id": current_user["id"], "paid_by_name": current_user["name"],
        "payment_reference": (data.reference or "").strip() or None}})
    await _alert_advisor(order_id, o.get("checkin_by_id"), "Comisión pagada",
                         f"{o.get('plate')}: te pagaron {_cop(rec.get('approved_amount'))}")
    return {"message": "Comisión marcada como pagada"}


# ===================== Reportes en Excel =====================
REPORTS = {
    "liquidaciones": {"title": "Liquidaciones de asesores e instaladores", "roles": [UserRole.ADMIN, UserRole.LIQUIDACIONES]},
    "servicios-diario": {"title": "Informe diario de servicios y autos sin salir", "roles": [UserRole.ADMIN, UserRole.COORDINADOR]},
    "pagos": {"title": "Pagos por día y método", "roles": [UserRole.ADMIN, UserRole.FACTURACION, UserRole.GERENCIA]},
    "retenciones": {"title": "Retenciones", "roles": [UserRole.ADMIN, UserRole.FACTURACION]},
    "agendamiento": {"title": "Agendamiento por asesor", "roles": [UserRole.ADMIN, UserRole.COORDINADOR]},
    "calidad": {"title": "Control de calidad", "roles": [UserRole.ADMIN, UserRole.CALIDAD, UserRole.COORDINADOR]},
    "inventario": {"title": "Inventario", "roles": [UserRole.ADMIN, UserRole.COORDINADOR]},
}
_C = lambda h, k, kind="text", w=16: (h, k, kind, w)  # noqa: E731  columna de reporte


def _techs(o: dict) -> str:
    return _techs_label(o)


def _services_text(o: dict) -> str:
    return ", ".join(_service_label(s) for s in (o.get("services") or []))


async def _report_liquidaciones(start: str, end: str) -> List[dict]:
    charges = await db.technician_charges.find({"created_at": {"$gte": start, "$lt": end}}, {"_id": 0}).sort("created_at", 1).to_list(5000)
    inst = [{
        "fecha": c.get("created_at"), "tecnico": c.get("technician_name"), "rol": c.get("technician_role"),
        "orden": c.get("order_code"), "placa": c.get("plate"), "vehiculo": f"{c.get('brand') or ''} {c.get('model') or ''}".strip(),
        "tipo": ((c.get("tariff") or {}).get("vehicle_type") or "").capitalize(),
        "detalle": " | ".join(f"{l['concept']}: {_cop(l['amount'])}" for l in (c.get("tariff") or {}).get("lines") or []),
        "solicitado": c.get("amount") or 0, "aprobado": c.get("approved_amount") or 0,
        "pagado": (c.get("approved_amount") or 0) if c.get("status") == "pagado" else 0,
        "estado": CHARGE_LABELS.get(c.get("status"), c.get("status")), "fecha_pago": c.get("paid_at"),
        "referencia": c.get("payment_reference"), "notas": c.get("notes"),
    } for c in charges]
    orders = await db.orders.find(
        {"checkin_by_id": {"$nin": [None, ""]}, "is_postventa": {"$ne": True}, "status": {"$nin": ADVISOR_ORDER_EXCLUDED},
         "ingreso_at": {"$gte": start, "$lt": end}},
        {"_id": 0, "inspection_photos": 0, "service_completion_photos": 0, "quality_photos": 0, "signature_url": 0},
    ).sort("ingreso_at", 1).to_list(5000)
    recs = {r["order_id"]: r async for r in db.advisor_commissions.find({"order_id": {"$in": [o["id"] for o in orders]}}, {"_id": 0})}
    adv = []
    for o in orders:
        r = _advisor_commission_row(o, recs.get(o["id"]))
        adv.append({
            "fecha": r["ingreso_at"], "asesor": r["advisor_name"], "orden": r["order_code"], "placa": r["plate"],
            "cliente": r["client_name"], "venta": r["order_total"],
            "pago_cliente": PAYMENT_STATUS_LABELS.get(r["payment_status"], r["payment_status"]),
            "detalle": " | ".join(f"{l['concept']}: {_cop(l['amount'])}" for l in r["commission"]["lines"]),
            "sin_tarifa": ", ".join(r["commission"]["without_rate"]),
            "comision": r["amount"], "aprobado": r["approved_amount"] or 0,
            "pagado": (r["approved_amount"] or 0) if r["status"] == "pagado" else 0,
            "estado": CHARGE_LABELS.get(r["status"], r["status"]), "fecha_pago": r["paid_at"], "referencia": r["payment_reference"],
        })
    sum_cols = {"cobros": "count", "solicitado": "sum:solicitado", "aprobado": "sum:aprobado", "pagado": "sum:pagado"}
    inst_sum = summarize(inst, "tecnico", sum_cols)
    adv_sum = summarize(adv, "asesor", {"ventas": "count", "comision": "sum:comision", "aprobado": "sum:aprobado", "pagado": "sum:pagado"})
    for r in inst_sum + adv_sum:
        r["por_pagar"] = r["aprobado"] - r["pagado"]
    return [
        {"title": "Resumen instaladores", "columns": [_C("Técnico", "tecnico", w=26), _C("Cobros", "cobros", "int", 10),
                                                      _C("Solicitado", "solicitado", "money"), _C("Aprobado", "aprobado", "money"),
                                                      _C("Pagado", "pagado", "money"), _C("Por pagar", "por_pagar", "money")],
         "rows": inst_sum, "totals": ["cobros", "solicitado", "aprobado", "pagado", "por_pagar"]},
        {"title": "Instaladores", "subtitle": "Cobros de técnicos enviados en el periodo", "columns": [
            _C("Fecha", "fecha", "datetime"), _C("Técnico", "tecnico", w=22), _C("Rol", "rol", w=10), _C("Orden", "orden", w=12),
            _C("Placa", "placa", w=10), _C("Vehículo", "vehiculo", w=18), _C("Tipo", "tipo", w=12), _C("Detalle tarifa", "detalle", w=50),
            _C("Solicitado", "solicitado", "money"), _C("Aprobado", "aprobado", "money"), _C("Pagado", "pagado", "money"),
            _C("Estado", "estado", w=18), _C("Fecha pago", "fecha_pago", "datetime"), _C("Referencia", "referencia", w=18),
            _C("Notas", "notas", w=30)], "rows": inst, "totals": ["solicitado", "aprobado", "pagado"]},
        {"title": "Resumen asesores", "columns": [_C("Asesor", "asesor", w=26), _C("Ventas", "ventas", "int", 10),
                                                  _C("Comisión", "comision", "money"), _C("Aprobado", "aprobado", "money"),
                                                  _C("Pagado", "pagado", "money"), _C("Por pagar", "por_pagar", "money")],
         "rows": adv_sum, "totals": ["ventas", "comision", "aprobado", "pagado", "por_pagar"]},
        {"title": "Asesores", "subtitle": "Comisión de cada check-in del periodo", "columns": [
            _C("Check-in", "fecha", "datetime"), _C("Asesor", "asesor", w=22), _C("Orden", "orden", w=12), _C("Placa", "placa", w=10),
            _C("Cliente", "cliente", w=24), _C("Venta", "venta", "money"), _C("Pago cliente", "pago_cliente", w=14),
            _C("Detalle comisión", "detalle", w=50), _C("Sin tarifa", "sin_tarifa", w=24), _C("Comisión", "comision", "money"),
            _C("Aprobado", "aprobado", "money"), _C("Pagado", "pagado", "money"), _C("Estado", "estado", w=18),
            _C("Fecha pago", "fecha_pago", "datetime"), _C("Referencia", "referencia", w=18)],
         "rows": adv, "totals": ["venta", "comision", "aprobado", "pagado"]},
    ]


async def _report_servicios_diario(start: str, end: str) -> List[dict]:
    proj = {"_id": 0, "inspection_photos": 0, "service_completion_photos": 0, "quality_photos": 0, "signature_url": 0, "profile_photo_url": 0}
    day = await db.orders.find({"$or": [{"ingreso_at": {"$gte": start, "$lt": end}},
                                        {"service_completed_at": {"$gte": start, "$lt": end}},
                                        {"delivered_at": {"$gte": start, "$lt": end}}]}, proj).sort("ingreso_at", 1).to_list(2000)
    inside = lambda v: bool(v) and start <= v < end  # noqa: E731

    def row(o: dict) -> dict:
        b = _order_balance(o)
        return {
            "orden": o.get("order_code"), "placa": o.get("plate"), "vehiculo": f"{o.get('brand') or ''} {o.get('model') or ''}".strip(),
            "cliente": o.get("client_name"), "telefono": o.get("client_phone"), "servicios": _services_text(o),
            "tecnicos": _techs(o), "asesor": o.get("checkin_by_name"), "estado": STATUS_LABELS.get(o.get("status"), o.get("status")),
            "calidad": (o.get("quality_status") or "").capitalize(), "ingreso": o.get("ingreso_at"),
            "terminado": o.get("service_completed_at"), "entregado": o.get("delivered_at"),
            "total": b["total"], "abonado": b["paid"], "saldo": b["balance"],
            "certificado": (o.get("exit_certificate") or {}).get("number"),
        }
    day_rows = []
    for o in day:
        r = row(o)
        r["movimiento"] = " · ".join(x for x, v in (("Ingresó", o.get("ingreso_at")), ("Terminado", o.get("service_completed_at")),
                                                   ("Entregado", o.get("delivered_at"))) if inside(v))
        day_rows.append(r)
    pending = await db.orders.find(
        {"ingreso_at": {"$nin": [None, ""]}, "delivered_at": {"$in": [None]},
         "status": {"$nin": [OrderStatus.ENTREGADO.value, OrderStatus.DESISTIMIENTO.value, OrderStatus.AGENDADO.value]}},
        proj).sort("ingreso_at", 1).to_list(2000)
    now = datetime.now(timezone.utc)
    pend_rows = []
    for o in pending:
        r = row(o)
        try:
            r["dias"] = (now - datetime.fromisoformat(o["ingreso_at"].replace("Z", "+00:00"))).days
        except (ValueError, AttributeError):
            r["dias"] = None
        pend_rows.append(r)
    base_cols = [_C("Orden", "orden", w=12), _C("Placa", "placa", w=10), _C("Vehículo", "vehiculo", w=18), _C("Cliente", "cliente", w=24),
                 _C("Teléfono", "telefono", w=14), _C("Servicios", "servicios", w=40), _C("Técnicos", "tecnicos", w=24),
                 _C("Asesor check-in", "asesor", w=20), _C("Estado", "estado", w=20), _C("Calidad", "calidad", w=12),
                 _C("Ingreso", "ingreso", "datetime"), _C("Terminado", "terminado", "datetime")]
    money = [_C("Total", "total", "money"), _C("Abonado", "abonado", "money"), _C("Saldo", "saldo", "money")]
    return [
        {"title": "Servicios del día", "subtitle": "Autos que ingresaron, terminaron o se entregaron", "columns":
            [_C("Movimiento", "movimiento", w=26)] + base_cols + [_C("Entregado", "entregado", "datetime")] + money,
         "rows": day_rows, "totals": ["total", "abonado", "saldo"]},
        {"title": "Autos sin salir", "subtitle": "Vehículos en el taller que aún no se entregan (a la fecha)", "columns":
            base_cols + [_C("Días en taller", "dias", "int", 12)] + money + [_C("Certificado salida", "certificado", w=16)],
         "rows": pend_rows, "totals": ["total", "abonado", "saldo"]},
    ]


async def _report_pagos(start: str, end: str) -> List[dict]:
    pays = await db.payments.find({"created_at": {"$gte": start, "$lt": end}}, {"_id": 0}).sort("created_at", 1).to_list(10000)
    rows = [{
        "fecha": p.get("created_at"), "dia": (local_dt(p.get("created_at")) or datetime.now()).strftime("%Y-%m-%d"),
        "orden": p.get("order_code"), "placa": p.get("plate"), "cliente": p.get("client_name"), "cedula": p.get("client_cedula"),
        "metodo": METHOD_LABELS.get(p.get("method"), p.get("method")), "valor": p.get("amount") or 0,
        "referencia": p.get("reference"), "notas": p.get("notes"), "registro": p.get("created_by_name"),
    } for p in pays]
    methods = sorted({r["metodo"] or "-" for r in rows})
    by_day: Dict[str, dict] = {}
    for r in rows:
        d = by_day.setdefault(r["dia"], {"dia": r["dia"], "total": 0, "pagos": 0, **{m: 0 for m in methods}})
        d[r["metodo"] or "-"] += r["valor"]
        d["total"] += r["valor"]
        d["pagos"] += 1
    by_method = summarize(rows, "metodo", {"pagos": "count", "valor": "sum:valor"})
    return [
        {"title": "Por día y método", "columns": [_C("Día", "dia", "date", 12), _C("Pagos", "pagos", "int", 10)]
            + [_C(m, m, "money") for m in methods] + [_C("Total", "total", "money")],
         "rows": [by_day[k] for k in sorted(by_day)], "totals": ["pagos", *methods, "total"]},
        {"title": "Por método", "columns": [_C("Método", "metodo", w=18), _C("Pagos", "pagos", "int", 10), _C("Total", "valor", "money")],
         "rows": by_method, "totals": ["pagos", "valor"]},
        {"title": "Detalle de pagos", "columns": [
            _C("Fecha", "fecha", "datetime"), _C("Orden", "orden", w=12), _C("Placa", "placa", w=10), _C("Cliente", "cliente", w=24),
            _C("Cédula/NIT", "cedula", w=14), _C("Método", "metodo", w=14), _C("Valor", "valor", "money"),
            _C("Referencia", "referencia", w=18), _C("Notas", "notas", w=26), _C("Registrado por", "registro", w=20)],
         "rows": rows, "totals": ["valor"]},
    ]


async def _report_retenciones(start: str, end: str) -> List[dict]:
    items = await db.retentions.find({"applied_at": {"$gte": start, "$lt": end}}, {"_id": 0}).sort("applied_at", -1).to_list(5000)
    latest: Dict[str, dict] = {}
    for r in items:
        latest.setdefault(r["order_id"], r)  # la última aplicada de cada orden
    orders = {o["id"]: o for o in await db.orders.find({"id": {"$in": list(latest)}},
                                                       {"_id": 0, "id": 1, "client_razon_social": 1, "invoice_number": 1, "client_cedula": 1}).to_list(5000)}
    rows = []
    for r in sorted(latest.values(), key=lambda x: x.get("applied_at") or ""):
        o = orders.get(r["order_id"]) or {}
        ica_unit = "/1000" if r.get("reteica_unit") == "por_mil" else "%"
        rows.append({
            "fecha": r.get("applied_at"), "cliente": r.get("client_name"), "razon": o.get("client_razon_social"),
            "nit": o.get("client_cedula") or r.get("client_cedula"), "placa": r.get("plate"), "orden": r.get("order_code"),
            "ciudad": r.get("city"), "factura": o.get("invoice_number"), "certificado": r.get("certificate_number"),
            "sin_retencion": "Sí" if r.get("no_aplica") else "No",
            "base": r.get("retention_base") if r.get("retention_base") is not None else r.get("order_total_before"),
            "total_factura": r.get("order_total_before") or 0,
            "tarifa_rf": f"{r['retefuente_rate']}%" if r.get("retefuente_applied") else "", "retefuente": r.get("retefuente_amount") or 0,
            "tarifa_ica": f"{r['reteica_rate']}{ica_unit}" if r.get("reteica_applied") else "", "ica": r.get("reteica_amount") or 0,
            "total": r.get("total_retention") or 0, "a_pagar": r.get("order_total_after") or 0, "por": r.get("applied_by_name"),
        })
    by_client = summarize([x for x in rows if x["sin_retencion"] == "No"], "cliente",
                          {"ordenes": "count", "retefuente": "sum:retefuente", "ica": "sum:ica", "total": "sum:total"})
    return [
        {"title": "Retenciones", "subtitle": "Retención vigente de cada orden aplicada en el periodo", "columns": [
            _C("Fecha", "fecha", "datetime"), _C("Cliente", "cliente", w=24), _C("Razón social", "razon", w=24), _C("NIT/Cédula", "nit", w=14),
            _C("Placa", "placa", w=10), _C("Orden", "orden", w=12), _C("Ciudad", "ciudad", w=12), _C("Factura", "factura", w=22),
            _C("Certificado", "certificado", w=14), _C("Sin retención", "sin_retencion", w=10), _C("Base (sin IVA)", "base", "money"),
            _C("Total factura", "total_factura", "money"), _C("Tarifa Retefuente", "tarifa_rf", w=10), _C("Retefuente", "retefuente", "money"),
            _C("Tarifa ICA", "tarifa_ica", w=10), _C("ICA", "ica", "money"), _C("Total retenido", "total", "money"),
            _C("Valor a pagar cliente", "a_pagar", "money"), _C("Aplicada por", "por", w=18)],
         "rows": rows, "totals": ["base", "total_factura", "retefuente", "ica", "total", "a_pagar"]},
        {"title": "Por cliente", "columns": [_C("Cliente", "cliente", w=28), _C("Órdenes", "ordenes", "int", 10),
                                             _C("Retefuente", "retefuente", "money"), _C("ICA", "ica", "money"), _C("Total", "total", "money")],
         "rows": by_client, "totals": ["ordenes", "retefuente", "ica", "total"]},
    ]


async def _report_agendamiento(start: str, end: str) -> List[dict]:
    orders = await db.orders.find({"created_at": {"$gte": start, "$lt": end}},
                                  {"_id": 0, "inspection_photos": 0, "service_completion_photos": 0, "quality_photos": 0,
                                   "signature_url": 0, "profile_photo_url": 0}).sort("created_at", 1).to_list(5000)
    rows = [{
        "creada": o.get("created_at"), "asesor": o.get("created_by_name") or "Sin asesor", "cita": o.get("date"),
        "hora": o.get("scheduled_time"), "tipo": "Postventa" if o.get("is_postventa") else ("Prioridad" if o.get("is_priority") else "Normal"),
        "orden": o.get("order_code"), "placa": o.get("plate"), "cliente": o.get("client_name"), "telefono": o.get("client_phone"),
        "servicios": _services_text(o), "valor": float(o.get("final_value") or o.get("negotiated_value") or 0),
        "estado": STATUS_LABELS.get(o.get("status"), o.get("status")), "checkin": "Sí" if o.get("ingreso_at") else "No",
        "desistio": "Sí" if o.get("status") == OrderStatus.DESISTIMIENTO.value else "No",
        "checkin_por": o.get("checkin_by_name"), "descuento": o.get("discount_code"),
    } for o in orders]
    summary = summarize(rows, "asesor", {"citas": "count", "con_checkin": "count:checkin=Sí", "desistidas": "count:desistio=Sí", "valor": "sum:valor"})
    for r in summary:
        r["efectividad"] = round(r["con_checkin"] / r["citas"] * 100, 1) if r["citas"] else 0
    return [
        {"title": "Por asesor", "columns": [_C("Asesor", "asesor", w=26), _C("Citas", "citas", "int", 10), _C("Con check-in", "con_checkin", "int", 12),
                                            _C("Desistidas", "desistidas", "int", 12), _C("% check-in", "efectividad", "number", 12),
                                            _C("Valor agendado", "valor", "money", 18)],
         "rows": summary, "totals": ["citas", "con_checkin", "desistidas", "valor"]},
        {"title": "Citas", "subtitle": "Citas creadas en el periodo", "columns": [
            _C("Creada", "creada", "datetime"), _C("Asesor", "asesor", w=22), _C("Fecha cita", "cita", "date", 12), _C("Hora", "hora", w=8),
            _C("Tipo", "tipo", w=10), _C("Orden", "orden", w=12), _C("Placa", "placa", w=10), _C("Cliente", "cliente", w=24),
            _C("Teléfono", "telefono", w=14), _C("Servicios", "servicios", w=40), _C("Valor", "valor", "money"),
            _C("Estado", "estado", w=20), _C("Check-in", "checkin", w=9), _C("Check-in por", "checkin_por", w=20),
            _C("Código descuento", "descuento", w=14)], "rows": rows, "totals": ["valor"]},
    ]


async def _report_calidad(start: str, end: str) -> List[dict]:
    orders = await db.orders.find({"quality_reviews.at": {"$gte": start, "$lt": end}},
                                  {"_id": 0, "order_code": 1, "plate": 1, "brand": 1, "model": 1, "client_name": 1, "services": 1,
                                   "assigned_technician_name": 1, "assigned_technician_2_name": 1, "assigned_technicians": 1, "quality_reviews": 1,
                                   "installed_by_name": 1}).to_list(5000)
    rows = []
    for o in orders:
        for rv in o.get("quality_reviews") or []:
            if not (start <= (rv.get("at") or "") < end):
                continue
            rows.append({
                "fecha": rv.get("at"), "orden": o.get("order_code"), "placa": o.get("plate"),
                "vehiculo": f"{o.get('brand') or ''} {o.get('model') or ''}".strip(), "servicios": _services_text(o),
                "tecnico": o.get("assigned_technician_name") or o.get("installed_by_name") or "Sin técnico",
                "apoyo": _partners_of(o, o.get("assigned_technician_id")), "resultado": (rv.get("result") or "").capitalize(),
                "calificacion": rv.get("rating"), "novedades": " | ".join(f"{f['label']}{': ' + f['note'] if f.get('note') else ''}" for f in rv.get("failed") or []),
                "comentarios": rv.get("notes"), "revisor": rv.get("by_name"),
            })
    rows.sort(key=lambda r: r["fecha"] or "")
    summary = summarize(rows, "tecnico", {"revisiones": "count", "aprobadas": "count:resultado=Aprobado",
                                          "rechazadas": "count:resultado=Rechazado", "suma": "sum:calificacion"})
    for r in summary:
        rated = [x["calificacion"] for x in rows if x["tecnico"] == r["tecnico"] and x["calificacion"]]
        r["promedio"] = round(sum(rated) / len(rated), 2) if rated else None
        r["aprobacion"] = round(r["aprobadas"] / r["revisiones"] * 100, 1) if r["revisiones"] else 0
    return [
        {"title": "Por técnico", "columns": [_C("Técnico", "tecnico", w=26), _C("Revisiones", "revisiones", "int", 12),
                                             _C("Aprobadas", "aprobadas", "int", 12), _C("Rechazadas", "rechazadas", "int", 12),
                                             _C("% aprobación", "aprobacion", "number", 12), _C("Calificación promedio", "promedio", "number", 14)],
         "rows": summary, "totals": ["revisiones", "aprobadas", "rechazadas"]},
        {"title": "Revisiones", "subtitle": "Revisiones de calidad hechas en el periodo", "columns": [
            _C("Fecha", "fecha", "datetime"), _C("Orden", "orden", w=12), _C("Placa", "placa", w=10), _C("Vehículo", "vehiculo", w=18),
            _C("Servicios", "servicios", w=36), _C("Técnico", "tecnico", w=20), _C("Apoyo", "apoyo", w=20), _C("Resultado", "resultado", w=12),
            _C("Calificación (1-5)", "calificacion", "int", 12), _C("Novedades", "novedades", w=40), _C("Comentarios", "comentarios", w=36),
            _C("Revisó", "revisor", w=18)], "rows": rows},
    ]


async def _report_inventario(start: str, end: str) -> List[dict]:
    items = await db.inventory.find({"active": {"$ne": False}}, {"_id": 0}).sort([("categoria", 1), ("nombre", 1)]).to_list(5000)
    rows = []
    for it in items:
        rollo = it.get("tipo_articulo") == "rollo"
        quedan = float(it.get("metros_restantes") or 0) if rollo else float(it.get("cantidad_restante") or 0)
        inicial = float(it.get("metros_iniciales") or 0) if rollo else float(it.get("cantidad_inicial") or 0)
        minimo = 5 if rollo else it.get("stock_minimo")
        low = quedan <= 0 or (minimo is not None and quedan < float(minimo))
        rows.append({
            "codigo": it.get("codigo"), "nombre": it.get("nombre"), "categoria": (it.get("categoria") or "").capitalize(),
            "tipo": "Rollo (metros)" if rollo else "Unidades", "referencia": it.get("tipo_rollo"),
            "inicial": inicial, "quedan": quedan, "usado": max(inicial - quedan, 0),
            "minimo": minimo, "alerta": ("Agotado" if quedan <= 0 else "Bajo") if low else "",
            "stock_corte": ("En corte" if it.get("en_stock_corte") is not False else "En bodega") if rollo else "",
            "sede": it.get("sede_nombre"), "costo": it.get("costo") or 0, "factura": it.get("factura_compra"), "ingreso": it.get("fecha_ingreso"),
        })
    names = {it["id"]: it for it in items}
    moves = await db.inventory_movements.find({"created_at": {"$gte": start, "$lt": end}}, {"_id": 0}).sort("created_at", 1).to_list(10000)
    move_rows = [{
        "fecha": m.get("created_at"), "codigo": (names.get(m.get("inventory_item_id")) or {}).get("codigo"),
        "nombre": (names.get(m.get("inventory_item_id")) or {}).get("nombre"), "tipo": m.get("type"),
        "metros": m.get("metros"), "cantidad": m.get("cantidad"), "motivo": m.get("reason"), "usuario": m.get("user_name"),
    } for m in moves]
    by_cat = summarize(rows, "categoria", {"articulos": "count", "quedan": "sum:quedan", "usado": "sum:usado", "alertas": "count:alerta=Bajo"})
    return [
        {"title": "Existencias", "subtitle": "Lo que queda de cada artículo (a la fecha)", "columns": [
            _C("Código", "codigo", w=12), _C("Artículo", "nombre", w=30), _C("Categoría", "categoria", w=14), _C("Tipo", "tipo", w=14),
            _C("Referencia", "referencia", w=22), _C("Inicial", "inicial", "number", 11), _C("Quedan", "quedan", "number", 11),
            _C("Usado", "usado", "number", 11), _C("Mínimo", "minimo", "number", 10), _C("Alerta", "alerta", w=10),
            _C("Stock", "stock_corte", w=11), _C("Sede", "sede", w=14), _C("Costo", "costo", "money"),
            _C("Factura compra", "factura", w=16), _C("Ingreso", "ingreso", "date", 12)], "rows": rows},
        {"title": "Por categoría", "columns": [_C("Categoría", "categoria", w=18), _C("Artículos", "articulos", "int", 12),
                                               _C("Quedan (m o und)", "quedan", "number", 16), _C("Usado", "usado", "number", 12),
                                               _C("Con stock bajo", "alertas", "int", 14)], "rows": by_cat, "totals": ["articulos"]},
        {"title": "Movimientos", "subtitle": "Descuentos y movimientos de inventario del periodo", "columns": [
            _C("Fecha", "fecha", "datetime"), _C("Código", "codigo", w=12), _C("Artículo", "nombre", w=28), _C("Movimiento", "tipo", w=20),
            _C("Metros", "metros", "number", 10), _C("Cantidad", "cantidad", "number", 10), _C("Motivo", "motivo", w=36),
            _C("Usuario", "usuario", w=18)], "rows": move_rows, "totals": ["metros", "cantidad"]},
    ]


REPORT_BUILDERS = {
    "liquidaciones": _report_liquidaciones, "servicios-diario": _report_servicios_diario, "pagos": _report_pagos,
    "retenciones": _report_retenciones, "agendamiento": _report_agendamiento, "calidad": _report_calidad,
    "inventario": _report_inventario,
}


@api_router.get("/reports")
async def list_reports(current_user: dict = Depends(get_current_user)):
    """Reportes que puede descargar el usuario."""
    return [{"id": k, "title": v["title"]} for k, v in REPORTS.items()
            if current_user["role"] in [r.value for r in v["roles"]]]


@api_router.get("/reports/{report_id}.xlsx")
async def download_report(report_id: str, date_from: Optional[str] = None, date_to: Optional[str] = None,
                          current_user: dict = Depends(get_current_user)):
    report = REPORTS.get(report_id)
    if not report:
        raise HTTPException(status_code=404, detail="Reporte no encontrado")
    if current_user["role"] not in [r.value for r in report["roles"]]:
        raise HTTPException(status_code=403, detail="No tienes acceso a este reporte")
    today = datetime.now(timezone(timedelta(hours=-5))).strftime("%Y-%m-%d")
    date_from, date_to = date_from or today, date_to or date_from or today
    try:
        start, end = range_bounds(date_from, date_to)
    except ValueError:
        raise HTTPException(status_code=400, detail="Fechas inválidas (AAAA-MM-DD)")
    if start >= end:
        raise HTTPException(status_code=400, detail="La fecha inicial debe ser anterior a la final")
    sheets = await REPORT_BUILDERS[report_id](start, end)
    period = date_from if date_from == date_to else f"{date_from} a {date_to}"
    data = await asyncio.to_thread(build_workbook, report["title"], period, sheets)
    filename = f"reporte_{report_id}_{date_from}{'' if date_from == date_to else '_' + date_to}.xlsx"
    return FastAPIResponse(content=data, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                           headers={"Content-Disposition": f'attachment; filename="{filename}"'})


@api_router.get("/orders-pending-invoice")
async def orders_pending_invoice(
    include_sent: bool = False,
    current_user: dict = Depends(require_roles([UserRole.ADMIN, UserRole.FACTURACION, UserRole.ASESOR, UserRole.COORDINADOR])),
):
    """Clientes que solicitaron factura electrónica. Por defecto solo pendientes; con include_sent=true incluye las ya enviadas."""
    query = {"requires_invoice": True}
    if not include_sent:
        query["invoice_sent_at"] = {"$in": [None]}
    cursor = db.orders.find(query, {"_id": 0}).sort("ingreso_at", -1).limit(300)
    out = []
    async for o in cursor:
        b = _order_balance(o)
        out.append({
            "id": o["id"],
            "order_code": o.get("order_code"),
            "plate": o.get("plate"),
            "client_name": o.get("client_name"),
            "client_cedula": o.get("client_cedula"),
            "client_email": o.get("client_email"),
            "client_phone": o.get("client_phone"),
            "client_razon_social": o.get("client_razon_social"),
            "status": o.get("status"),
            "ingreso_at": o.get("ingreso_at"),
            "invoice_number": o.get("invoice_number"),
            "invoice_sent_at": o.get("invoice_sent_at"),
            "retention_applied": bool(o.get("retention_applied")),
            "retention_snapshot": o.get("retention_snapshot"),
            "retention_base": _retention_base(o)["base"],
            **b,
        })
    return out


class ApplyRetention(BaseModel):
    city: Optional[str] = None
    apply_reteica: bool = False
    reteica_rate: Optional[float] = None  # por mil (‰) ej: 6.9 → 6,9/1000
    apply_retefuente: bool = False
    retefuente_rate: Optional[float] = None  # % ej: 2.5
    update_identity: bool = False
    new_cedula: Optional[str] = None
    new_razon_social: Optional[str] = None
    no_aplica: bool = False


@api_router.post("/orders/{order_id}/apply-retention")
async def apply_retention(
    order_id: str,
    data: ApplyRetention,
    current_user: dict = Depends(require_roles([UserRole.ADMIN, UserRole.FACTURACION, UserRole.ASESOR, UserRole.COORDINADOR])),
):
    """Aplica retenciones (Reteica/Retefuente) sobre la orden y opcionalmente actualiza
    cédula/razón social. Requerido antes de enviar la factura electrónica."""
    order = await db.orders.find_one({"id": order_id}, {"_id": 0})
    if not order:
        raise HTTPException(status_code=404, detail="Orden no encontrada")

    amounts = _retention_base(order)
    total, base = amounts["total"], amounts["base"]
    reteica_amt = 0
    retefuente_amt = 0

    if not data.no_aplica:
        if data.apply_reteica:
            if data.reteica_rate is None or data.reteica_rate < 0:
                raise HTTPException(status_code=400, detail="Tasa de Reteica inválida")
            reteica_amt = _round_peso(base * data.reteica_rate / 1000.0)
        if data.apply_retefuente:
            if data.retefuente_rate is None or data.retefuente_rate < 0:
                raise HTTPException(status_code=400, detail="Tasa de Retefuente inválida")
            retefuente_amt = _round_peso(base * data.retefuente_rate / 100.0)

    total_ret = round(reteica_amt + retefuente_amt, 2)
    now = datetime.now(timezone.utc).isoformat()

    retention_doc = {
        "id": str(uuid.uuid4()),
        "order_id": order_id,
        "order_code": order.get("order_code"),
        "plate": order.get("plate"),
        "client_name": order.get("client_name"),
        "client_cedula": data.new_cedula if data.update_identity and data.new_cedula else order.get("client_cedula"),
        "city": data.city,
        "no_aplica": bool(data.no_aplica),
        "reteica_applied": bool(data.apply_reteica) and not data.no_aplica,
        "reteica_rate": data.reteica_rate,
        "reteica_unit": "por_mil",
        "reteica_amount": reteica_amt,
        "retefuente_applied": bool(data.apply_retefuente) and not data.no_aplica,
        "retefuente_rate": data.retefuente_rate,
        "retefuente_amount": retefuente_amt,
        "total_retention": total_ret,
        "retention_base": base,
        "iva": amounts["iva"],
        "order_total_before": total,
        "order_total_after": round(total - total_ret, 2),
        "identity_updated": bool(data.update_identity),
        "old_cedula": order.get("client_cedula") if data.update_identity else None,
        "old_razon_social": order.get("client_razon_social") if data.update_identity else None,
        "new_cedula": data.new_cedula if data.update_identity else None,
        "new_razon_social": data.new_razon_social if data.update_identity else None,
        "applied_at": now,
        "applied_by": current_user["id"],
        "applied_by_name": current_user["name"],
    }
    await db.retentions.insert_one(retention_doc)
    retention_doc.pop("_id", None)

    # Update order with retention snapshot
    order_update = {
        "retention_applied": True,
        "retention_snapshot": {
            "no_aplica": bool(data.no_aplica),
            "city": data.city,
            "reteica_rate": data.reteica_rate if data.apply_reteica and not data.no_aplica else None,
            "reteica_unit": "por_mil",
            "reteica_amount": reteica_amt,
            "retefuente_rate": data.retefuente_rate if data.apply_retefuente and not data.no_aplica else None,
            "retefuente_amount": retefuente_amt,
            "total_retention": total_ret,
            "retention_base": base,
        },
        "retention_applied_at": now,
        "retention_applied_by": current_user["name"],
        "updated_at": now,
    }
    if data.update_identity:
        if data.new_cedula:
            order_update["client_cedula"] = data.new_cedula
        if data.new_razon_social:
            order_update["client_razon_social"] = data.new_razon_social

    await db.orders.update_one({"id": order_id}, {"$set": order_update})

    # Propagar el cambio de identidad a TODAS las órdenes históricas/futuras del cliente
    if data.update_identity and (data.new_cedula or data.new_razon_social):
        # Match por client_name (case-insensitive) O por client_cedula previa
        query_or = []
        if order.get("client_name"):
            query_or.append({"client_name": order["client_name"]})
        if order.get("client_cedula"):
            query_or.append({"client_cedula": order["client_cedula"]})
        if query_or:
            propagate = {"updated_at": now}
            if data.new_cedula:
                propagate["client_cedula"] = data.new_cedula
            if data.new_razon_social:
                propagate["client_razon_social"] = data.new_razon_social
            await db.orders.update_many({"$or": query_or, "id": {"$ne": order_id}}, {"$set": propagate})

    return {"message": "Retención aplicada", "retention": retention_doc}


@api_router.get("/retentions")
async def list_retentions(
    q: Optional[str] = None,
    current_user: dict = Depends(require_roles([UserRole.ADMIN, UserRole.FACTURACION])),
):
    """Reporte de retenciones aplicadas (para sección Impuestos)."""
    filt = {}
    if q:
        rx = re.compile(re.escape(q), re.IGNORECASE)
        filt["$or"] = [
            {"plate": rx}, {"client_cedula": rx},
            {"client_name": rx}, {"order_code": rx}, {"city": rx},
        ]
    items = await db.retentions.find(filt, {"_id": 0}).sort("applied_at", -1).to_list(500)
    # Summary totals
    total_reteica = sum(float(r.get("reteica_amount") or 0) for r in items)
    total_retefuente = sum(float(r.get("retefuente_amount") or 0) for r in items)
    return {
        "items": items,
        "summary": {
            "count": len(items),
            "total_reteica": round(total_reteica, 2),
            "total_retefuente": round(total_retefuente, 2),
            "total_retention": round(total_reteica + total_retefuente, 2),
        },
    }


RETENTION_ROLES = [UserRole.ADMIN, UserRole.FACTURACION, UserRole.ASESOR, UserRole.COORDINADOR]


@api_router.get("/retentions/registry")
async def retentions_registry(
    q: Optional[str] = None,
    current_user: dict = Depends(require_roles(RETENTION_ROLES)),
):
    """Sección Retenciones: la retención vigente de cada orden (la última aplicada), con datos del cliente y del auto."""
    filt: Dict[str, Any] = {}
    if q:
        rx = re.compile(re.escape(q), re.IGNORECASE)
        filt["$or"] = [{"plate": rx}, {"client_cedula": rx}, {"client_name": rx},
                       {"order_code": rx}, {"city": rx}, {"certificate_number": rx}]
    items = await db.retentions.find(filt, {"_id": 0}).sort("applied_at", -1).to_list(2000)
    current: Dict[str, dict] = {}
    for r in items:
        if r["order_id"] in current:
            current[r["order_id"]]["times_modified"] += 1
        else:
            current[r["order_id"]] = {**r, "times_modified": 0}
    orders = await db.orders.find(
        {"id": {"$in": list(current)}},
        {"_id": 0, "id": 1, "brand": 1, "model": 1, "color": 1, "client_name": 1, "client_cedula": 1,
         "client_razon_social": 1, "client_email": 1, "invoice_number": 1, "retention_snapshot": 1, "requires_invoice": 1,
         "final_value": 1, "negotiated_value": 1},
    ).to_list(2000)
    by_id = {o["id"]: o for o in orders}
    out = []
    for oid, r in current.items():
        o = by_id.get(oid) or {}
        base = r.get("retention_base")
        if base is None:  # retenciones anteriores a la liquidación sobre la base sin IVA
            base = r.get("order_total_before") or 0
        out.append({
            **r,
            "retention_base": base,
            "brand": o.get("brand"), "model": o.get("model"), "color": o.get("color"),
            # Datos actuales del cliente (pudieron cambiar con "Cambiar NIT/Cédula")
            "client_name": o.get("client_name") or r.get("client_name"),
            "client_cedula": o.get("client_cedula") or r.get("client_cedula"),
            "client_razon_social": o.get("client_razon_social"),
            "client_email": o.get("client_email"),
            "invoice_number": o.get("invoice_number"),
        })
    with_ret = [r for r in out if not r.get("no_aplica")]
    return {
        "items": out,
        "summary": {
            "orders": len(out),
            "with_retention": len(with_ret),
            "clients": len({(r.get("client_cedula") or r.get("client_name") or "").strip().lower() for r in out}),
            "total_reteica": round(sum(float(r.get("reteica_amount") or 0) for r in with_ret), 2),
            "total_retefuente": round(sum(float(r.get("retefuente_amount") or 0) for r in with_ret), 2),
            "total_retention": round(sum(float(r.get("total_retention") or 0) for r in with_ret), 2),
        },
    }


@api_router.get("/retentions/{retention_id}/certificate.pdf")
async def retention_certificate_pdf(retention_id: str, current_user: dict = Depends(require_roles(RETENTION_ROLES))):
    """Certificado de retención en PDF. El número (CR-AAAA-00001) se asigna la primera vez que se genera."""
    ret = await db.retentions.find_one({"id": retention_id}, {"_id": 0})
    if not ret:
        raise HTTPException(status_code=404, detail="Retención no encontrada")
    if ret.get("no_aplica"):
        raise HTTPException(status_code=400, detail="Esta orden quedó sin retención: no hay certificado")
    if not ret.get("certificate_number"):
        year = datetime.now(timezone.utc).strftime("%Y")
        counter = await db.counters.find_one_and_update(
            {"id": f"retention_certificate_{year}"}, {"$inc": {"seq": 1}}, upsert=True, return_document=True,
        )
        number = f"CR-{year}-{int(counter['seq']):05d}"
        now = datetime.now(timezone.utc).isoformat()
        # Solo la primera solicitud asigna el número (evita dos números si se pide dos veces a la vez)
        await db.retentions.update_one(
            {"id": retention_id, "certificate_number": {"$in": [None]}},
            {"$set": {"certificate_number": number, "certificate_issued_at": now,
                      "certificate_issued_by_name": current_user["name"]}},
        )
        ret = await db.retentions.find_one({"id": retention_id}, {"_id": 0})
    order = await db.orders.find_one({"id": ret["order_id"]}, {"_id": 0}) or {}
    pdf_bytes = await asyncio.to_thread(build_retention_certificate, ret, order)
    return FastAPIResponse(content=pdf_bytes, media_type="application/pdf",
                           headers={"Content-Disposition": f'attachment; filename="certificado_retencion_{ret["certificate_number"]}.pdf"'})


class UpdateClientEmail(BaseModel):
    client_email: str


class UpdateOrderServices(BaseModel):
    services: List[ServiceItem]
    password: str          # contraseña de autorización (settings.update_order_pin, por defecto 00000)
    reason: Optional[str] = None


def _services_gross(services: List[ServiceItem]) -> float:
    """Suma de servicios + extras (sin descuento ni IVA)."""
    total = 0.0
    for s in services:
        total += float(s.price or 0)
        for e in (s.extras or []):
            total += float((e or {}).get("price") or 0)
    return round(total, 2)


@api_router.post("/orders/{order_id}/update-services")
async def update_order_services(
    order_id: str,
    data: UpdateOrderServices,
    current_user: dict = Depends(require_roles([UserRole.ADMIN, UserRole.ASESOR, UserRole.COORDINADOR])),
):
    """Actualiza la orden: agrega/quita servicios o cambia sus valores. Requiere contraseña.
    Recalcula el valor de la orden reaplicando el descuento y el IVA que ya tenía."""
    order = await db.orders.find_one({"id": order_id}, {"_id": 0})
    if not order:
        raise HTTPException(status_code=404, detail="Orden no encontrada")
    if order.get("status") in (OrderStatus.ENTREGADO.value, OrderStatus.DESISTIMIENTO.value):
        raise HTTPException(status_code=400, detail="No se puede actualizar una orden entregada o desistida")

    # Se autoriza con el PIN personal de quien actualiza la orden
    await _check_own_pin(current_user["id"], data.password, "actualizar la orden")

    if not data.services:
        raise HTTPException(status_code=400, detail="La orden debe tener al menos un servicio")
    for s in data.services:
        if float(s.price or 0) < 0:
            raise HTTPException(status_code=400, detail="El valor de un servicio no puede ser negativo")
        if s.no_charge:
            if not order.get("is_postventa"):
                raise HTTPException(status_code=400, detail="Solo los servicios de postventa pueden marcarse sin pago")
            s.price = 0

    gross = _services_gross(data.services)
    items_disc = _apply_item_discounts(data.services)
    now = datetime.now(timezone.utc).isoformat()
    checked_in = order.get("final_value") is not None
    with_iva = bool(checked_in and order.get("requires_invoice"))
    # Descuentos sobre la base sin IVA y luego IVA 19% (igual que el check-in y el PDF)
    price = _price_with_discount_and_iva(gross, order.get("discount_type"), order.get("discount_value"), with_iva, items_disc)
    disc_amount = price["discount"]
    net = round(price["total"], 2)
    if with_iva:
        gross = gross + _round_peso(gross * IVA_RATE)  # valor antes del descuento, con IVA

    update_data = {
        "services": [s.model_dump() for s in data.services],
        "last_updated_by_id": current_user["id"],
        "last_updated_by_name": current_user["name"],
        "last_updated_at": now,
        "updated_at": now,
        "items_discount_amount": items_disc or None,
    }
    if order.get("discount_type"):
        update_data["discount_amount"] = disc_amount
    if checked_in:
        update_data["final_value"] = net
        update_data["final_value_before_discount"] = gross if (order.get("discount_type") or items_disc) else order.get("final_value_before_discount")
        update_data["tax_base"] = price["tax_base"]
        update_data["iva_amount"] = price["iva"]
    else:
        update_data["negotiated_value"] = net
        update_data["negotiated_value_before_discount"] = gross

    await db.orders.update_one({"id": order_id}, {"$set": update_data})

    old_total = float(order.get("final_value") if checked_in else (order.get("negotiated_value") or 0))
    await log_order_history(
        order_id, "ORDEN_ACTUALIZADA",
        order.get("status"), order.get("status"),
        current_user["id"], current_user["name"],
        {
            "reason": data.reason,
            "old_services": [x.get("description") or x.get("service") for x in (order.get("services") or [])],
            "new_services": [s.description or s.service for s in data.services],
            "old_total": old_total,
            "new_total": net,
        },
    )

    updated = await db.orders.find_one({"id": order_id}, {"_id": 0})
    try:
        await _sync_accessory_request(updated, current_user)
        updated = await db.orders.find_one({"id": order_id}, {"_id": 0})
    except Exception as e:
        logger.error(f"[accesorios] sync tras actualizar orden {order_id}: {e}")
    return {"message": "Orden actualizada", "order": updated}


# ==================== SOLICITUDES DE ACCESORIOS ====================
# Si la orden lleva accesorios, al aprobar el ingreso se crea una solicitud para el
# usuario de accesorios: la despacha del inventario y la entrega al técnico instalador.

def _accessory_catalog_ids() -> set:
    return {s["id"] for s in SERVICES_CATALOG.get("accesorios", {}).get("services", [])}


def _accessory_items_from_services(services: List[dict]) -> List[dict]:
    """Servicios de la orden que son accesorios (por id del catálogo o categoría 'Accesorios')."""
    ids = _accessory_catalog_ids()
    names = {s["id"]: s["name"] for s in SERVICES_CATALOG.get("accesorios", {}).get("services", [])}
    items = []
    for svc in services or []:
        if not isinstance(svc, dict):
            continue
        sid = svc.get("service") or ""
        desc = (svc.get("description") or "").strip()
        if sid not in ids and not desc.lower().startswith("accesorio"):
            continue
        name = names.get(sid) or (desc.split(" - ", 1)[1] if " - " in desc else desc) or sid
        items.append({"service_id": sid, "name": name, "cantidad": 1})
    return items


def _accessory_key(item: dict) -> str:
    return f"{item.get('service_id') or ''}::{(item.get('name') or '').lower()}"


async def _sync_accessory_request(order: dict, current_user: dict):
    """Crea o actualiza la solicitud pendiente de accesorios de la orden.
    Los accesorios ya despachados en solicitudes anteriores no se vuelven a pedir."""
    if not order or order.get("status") in (OrderStatus.AGENDADO.value, OrderStatus.ENTREGADO.value,
                                             OrderStatus.DESISTIMIENTO.value):
        return None
    wanted = _accessory_items_from_services(order.get("services") or [])

    done_counts: Dict[str, int] = {}
    pending = None
    async for req in db.accessory_requests.find({"order_id": order["id"], "status": {"$ne": "cancelada"}}, {"_id": 0}):
        if req["status"] == "pendiente":
            pending = req
            continue
        for it in req.get("items") or []:
            k = _accessory_key(it)
            done_counts[k] = done_counts.get(k, 0) + 1

    remaining = []
    for it in wanted:
        k = _accessory_key(it)
        if done_counts.get(k, 0) > 0:
            done_counts[k] -= 1
        else:
            remaining.append(it)

    now = datetime.now(timezone.utc).isoformat()
    if not remaining:
        if pending:
            await db.accessory_requests.update_one(
                {"id": pending["id"]}, {"$set": {"status": "cancelada", "updated_at": now}})
        await _refresh_order_accessory_status(order["id"])
        return None

    if pending:
        await db.accessory_requests.update_one(
            {"id": pending["id"]}, {"$set": {"items": remaining, "updated_at": now}})
        await _refresh_order_accessory_status(order["id"])
        return pending["id"]

    seq_doc = await db.accessory_requests.find_one({}, {"_id": 0, "seq": 1}, sort=[("seq", -1)])
    seq = ((seq_doc or {}).get("seq") or 0) + 1
    req = {
        "id": str(uuid.uuid4()),
        "seq": seq,
        "code": f"ACC-{seq:05d}",
        "order_id": order["id"],
        "order_code": order.get("order_code"),
        "plate": order.get("plate"),
        "client_name": order.get("client_name"),
        "brand": order.get("brand"),
        "model": order.get("model"),
        "items": remaining,
        "status": "pendiente",
        "requested_by_id": current_user["id"],
        "requested_by_name": current_user.get("name"),
        "created_at": now,
        "updated_at": now,
    }
    await db.accessory_requests.insert_one(req)
    await _refresh_order_accessory_status(order["id"])
    await create_alert(
        UserRole.ACCESORIOS.value, AlertType.SOLICITUD_ACCESORIOS,
        "Despachar accesorios",
        f"{req['code']} · Vehículo {order.get('plate')}: " + ", ".join(i["name"] for i in remaining),
        order["id"],
    )
    return req["id"]


async def _refresh_order_accessory_status(order_id: str):
    """Guarda en la orden el estado del pedido de accesorios: pendiente > despachado > entregado."""
    statuses = set()
    async for req in db.accessory_requests.find({"order_id": order_id, "status": {"$ne": "cancelada"}}, {"_id": 0, "status": 1}):
        statuses.add(req["status"])
    status = None
    for s_ in ("pendiente", "despachado", "entregado"):
        if s_ in statuses:
            status = s_
            break
    await db.orders.update_one({"id": order_id}, {"$set": {"accessory_status": status}})


@api_router.get("/accessory-requests")
async def list_accessory_requests(
    status: Optional[str] = None,
    order_id: Optional[str] = None,
    current_user: dict = Depends(require_roles([UserRole.ADMIN, UserRole.ACCESORIOS, UserRole.COORDINADOR,
                                                UserRole.ASESOR, UserRole.TECNICO])),
):
    query: Dict[str, Any] = {"status": status} if status else {"status": {"$ne": "cancelada"}}
    if order_id:
        query["order_id"] = order_id
    if current_user["role"] == UserRole.TECNICO.value:
        query["delivered_to_id"] = current_user["id"]
    reqs = await db.accessory_requests.find(query, {"_id": 0}).sort("seq", -1).to_list(500)
    order_ids = list({r["order_id"] for r in reqs})
    orders = {}
    if order_ids:
        async for o in db.orders.find({"id": {"$in": order_ids}},
                                      {"_id": 0, "id": 1, "status": 1, "assigned_technician_id": 1,
                                       "assigned_technician_name": 1, "sede_nombre": 1, "services": 1}):
            orders[o["id"]] = o
    for r in reqs:
        o = orders.get(r["order_id"]) or {}
        r["order_status"] = o.get("status")
        r["assigned_technician_id"] = o.get("assigned_technician_id")
        r["assigned_technician_name"] = o.get("assigned_technician_name")
        r["order_services"] = [s.get("description") or s.get("service") for s in (o.get("services") or [])
                               if isinstance(s, dict)]
    return reqs


@api_router.post("/inventory/test-accessories")
async def seed_test_accessories(current_user: dict = Depends(require_roles([UserRole.ADMIN, UserRole.ACCESORIOS]))):
    """Crea un inventario de prueba: 2 o 3 unidades de cada accesorio del catálogo que aún no tenga artículo."""
    existing = set()
    async for it in db.inventory.find({"active": True, "categoria": "accesorio"}, {"_id": 0, "linked_service": 1}):
        if it.get("linked_service"):
            existing.add(it["linked_service"])
    last = await db.inventory.find_one({}, {"_id": 0, "seq": 1}, sort=[("seq", -1)])
    seq = (last or {}).get("seq") or 0
    now = datetime.now(timezone.utc).isoformat()
    created = []
    for i, svc in enumerate(SERVICES_CATALOG.get("accesorios", {}).get("services", [])):
        if svc["id"] in existing:
            continue
        seq += 1
        qty = 2 if i % 2 == 0 else 3
        await db.inventory.insert_one({
            "id": str(uuid.uuid4()), "seq": seq, "codigo": f"INV-{seq:05d}",
            "nombre": svc["name"], "categoria": "accesorio", "tipo_articulo": "cantidad", "tipo_rollo": None,
            "factura_compra": None, "metros_iniciales": None, "metros_restantes": None,
            "cantidad_inicial": qty, "cantidad_restante": qty, "costo": 0, "linked_service": svc["id"],
            "sede_id": None, "sede_nombre": None, "fecha_ingreso": now, "notes": "Inventario de prueba",
            "stock_minimo": 1, "is_test": True, "active": True,
            "created_by": current_user["id"], "created_at": now, "updated_at": now,
        })
        created.append(f"{svc['name']} ({qty})")
    return {"created": created, "created_count": len(created), "skipped_count": len(existing)}


@api_router.post("/inventory/test-accessories/remove")
async def remove_test_accessories(current_user: dict = Depends(require_roles([UserRole.ADMIN, UserRole.ACCESORIOS]))):
    """Quita (desactiva) los artículos del inventario de prueba de accesorios."""
    res = await db.inventory.update_many(
        {"is_test": True, "active": True},
        {"$set": {"active": False, "updated_at": datetime.now(timezone.utc).isoformat()}},
    )
    return {"removed_count": res.modified_count}


class AccessoryDispatchItem(BaseModel):
    inventory_item_id: Optional[str] = None
    cantidad: int = 1
    service_name: Optional[str] = None  # servicio de la orden para el que se entrega


class AccessoryDispatch(BaseModel):
    items: List[AccessoryDispatchItem]
    technician_id: str  # técnico instalador que recibe los accesorios
    pin: str
    notes: Optional[str] = None


async def _check_accessory_pin(pin: str):
    """PIN para confirmar despachos de accesorios (settings.accessory_dispatch_pin, por defecto 00000)."""
    doc = await db.settings.find_one({"key": "accessory_dispatch_pin"}, {"_id": 0})
    expected = (doc or {}).get("value", "00000")
    if str(pin or "").strip() != str(expected).strip():
        raise HTTPException(status_code=400, detail="PIN de despacho incorrecto")


@api_router.post("/accessory-requests/{request_id}/dispatch")
async def dispatch_accessory_request(
    request_id: str,
    data: AccessoryDispatch,
    current_user: dict = Depends(require_roles([UserRole.ADMIN, UserRole.ACCESORIOS])),
):
    """Despacha el pedido al técnico instalador: descuenta cada accesorio del inventario,
    registra el técnico y el servicio de la orden para el que se entrega. Requiere PIN."""
    req = await db.accessory_requests.find_one({"id": request_id}, {"_id": 0})
    if not req:
        raise HTTPException(status_code=404, detail="Solicitud no encontrada")
    if req["status"] != "pendiente":
        raise HTTPException(status_code=400, detail="La solicitud ya fue despachada")
    if len(data.items) != len(req.get("items") or []):
        raise HTTPException(status_code=400, detail="Debes indicar cada accesorio de la solicitud")
    await _check_accessory_pin(data.pin)
    tech = await db.users.find_one({"id": data.technician_id, "role": UserRole.TECNICO.value}, {"_id": 0})
    if not tech:
        raise HTTPException(status_code=400, detail="Selecciona el técnico que recibe los accesorios")

    # Validar stock antes de descontar (sumando si dos accesorios salen del mismo artículo)
    needed: Dict[str, int] = {}
    for d in data.items:
        if d.cantidad is None or d.cantidad <= 0:
            raise HTTPException(status_code=400, detail="La cantidad debe ser mayor a 0")
        if d.inventory_item_id:
            needed[d.inventory_item_id] = needed.get(d.inventory_item_id, 0) + d.cantidad
    inv = {}
    for inv_id, qty in needed.items():
        it = await db.inventory.find_one({"id": inv_id, "active": True}, {"_id": 0})
        if not it or it.get("tipo_articulo") != "cantidad":
            raise HTTPException(status_code=400, detail="Artículo de inventario no válido")
        if (it.get("cantidad_restante") or 0) < qty:
            raise HTTPException(status_code=400,
                                detail=f"Stock insuficiente de {it['nombre']}: quedan {it.get('cantidad_restante') or 0}")
        inv[inv_id] = it

    now = datetime.now(timezone.utc).isoformat()
    user_name = current_user.get("name") or current_user.get("email")
    items = []
    for base, d in zip(req["items"], data.items):
        item = {**base, "cantidad": d.cantidad, "inventory_item_id": d.inventory_item_id,
                "service_name": (d.service_name or "").strip() or base.get("name"),
                "inventory_nombre": inv[d.inventory_item_id]["nombre"] if d.inventory_item_id else None,
                "inventory_codigo": inv[d.inventory_item_id].get("codigo") if d.inventory_item_id else None}
        items.append(item)
        if d.inventory_item_id:
            await db.inventory.update_one(
                {"id": d.inventory_item_id},
                {"$inc": {"cantidad_restante": -d.cantidad}, "$set": {"updated_at": now}})
            await db.inventory_movements.insert_one({
                "id": str(uuid.uuid4()),
                "inventory_item_id": d.inventory_item_id,
                "type": "deduct",
                "cantidad": d.cantidad,
                "reason": f"Despacho {req['code']} · {req.get('plate')} · {tech['name']}",
                "order_id": req["order_id"],
                "accessory_request_id": request_id,
                "user_id": current_user["id"],
                "user_name": user_name,
                "created_at": now,
            })

    await db.accessory_requests.update_one({"id": request_id}, {"$set": {
        "items": items,
        "status": "entregado",
        "dispatch_notes": data.notes,
        "dispatched_by_id": current_user["id"],
        "dispatched_by_name": user_name,
        "dispatched_at": now,
        "delivered_to_id": tech["id"],
        "delivered_to_name": tech["name"],
        "delivered_by_id": current_user["id"],
        "delivered_by_name": user_name,
        "delivered_at": now,
        "updated_at": now,
    }})
    await _refresh_order_accessory_status(req["order_id"])
    order = await db.orders.find_one({"id": req["order_id"]}, {"_id": 0, "status": 1})
    await log_order_history(
        req["order_id"], "ACCESORIOS_DESPACHADOS",
        (order or {}).get("status"), (order or {}).get("status"),
        current_user["id"], user_name,
        {"request": req["code"], "technician_name": tech["name"],
         "items": [f"{i['cantidad']} x {i['name']} → {i['service_name']}" for i in items]},
    )
    await db.alerts.insert_one({
        "id": str(uuid.uuid4()),
        "recipient_id": tech["id"],
        "alert_type": AlertType.ACCESORIOS_ENTREGADOS.value,
        "title": "Accesorios entregados",
        "message": f"Vehículo {req.get('plate')}: " + ", ".join(f"{i['cantidad']} x {i['name']} ({i['service_name']})" for i in items),
        "order_id": req["order_id"],
        "read": False,
        "created_at": now,
    })
    return await db.accessory_requests.find_one({"id": request_id}, {"_id": 0})


class AccessoryDeliver(BaseModel):
    technician_id: str
    pin: str
    notes: Optional[str] = None


@api_router.post("/accessory-requests/{request_id}/deliver")
async def deliver_accessory_request(
    request_id: str,
    data: AccessoryDeliver,
    current_user: dict = Depends(require_roles([UserRole.ADMIN, UserRole.ACCESORIOS])),
):
    """Entrega los accesorios despachados al técnico instalador."""
    req = await db.accessory_requests.find_one({"id": request_id}, {"_id": 0})
    if not req:
        raise HTTPException(status_code=404, detail="Solicitud no encontrada")
    if req["status"] != "despachado":
        raise HTTPException(status_code=400, detail="Primero debes despachar la solicitud")
    await _check_accessory_pin(data.pin)
    tech = await db.users.find_one({"id": data.technician_id, "role": UserRole.TECNICO.value}, {"_id": 0})
    if not tech:
        raise HTTPException(status_code=404, detail="Técnico no encontrado")

    now = datetime.now(timezone.utc).isoformat()
    user_name = current_user.get("name") or current_user.get("email")
    await db.accessory_requests.update_one({"id": request_id}, {"$set": {
        "status": "entregado",
        "delivered_to_id": tech["id"],
        "delivered_to_name": tech["name"],
        "delivery_notes": data.notes,
        "delivered_by_id": current_user["id"],
        "delivered_by_name": user_name,
        "delivered_at": now,
        "updated_at": now,
    }})
    await _refresh_order_accessory_status(req["order_id"])
    order = await db.orders.find_one({"id": req["order_id"]}, {"_id": 0, "status": 1})
    await log_order_history(
        req["order_id"], "ACCESORIOS_ENTREGADOS",
        (order or {}).get("status"), (order or {}).get("status"),
        current_user["id"], user_name,
        {"request": req["code"], "technician_name": tech["name"]},
    )
    await db.alerts.insert_one({
        "id": str(uuid.uuid4()),
        "recipient_id": tech["id"],
        "alert_type": AlertType.ACCESORIOS_ENTREGADOS.value,
        "title": "Accesorios entregados",
        "message": f"Vehículo {req.get('plate')}: " + ", ".join(f"{i.get('cantidad', 1)} x {i['name']}" for i in req["items"]),
        "order_id": req["order_id"],
        "read": False,
        "created_at": now,
    })
    return await db.accessory_requests.find_one({"id": request_id}, {"_id": 0})


class RescheduleAppointment(BaseModel):
    new_date: str          # YYYY-MM-DD
    new_time_slot: str     # franja_X o 'prioridad'
    pin: Optional[str] = None       # PIN (4 dígitos) de un coordinador o de un asesor
    password: Optional[str] = None  # compatibilidad: igual se trata como PIN
    reason: Optional[str] = None


RESCHEDULE_PIN_ROLES = [UserRole.COORDINADOR.value, UserRole.ASESOR.value]
_reschedule_pin_fails: Dict[str, List[datetime]] = {}


async def _reschedule_authorizer(pin: str, requester_id: str, roles: Optional[List[str]] = None,
                                 who: str = "de un coordinador o de un asesor") -> dict:
    """Devuelve quién autoriza: el usuario (de esos roles) dueño del PIN personal. 5 PIN errados del mismo usuario
    bloquean 5 minutos."""
    now = datetime.now(timezone.utc)
    recent = [t for t in _reschedule_pin_fails.get(requester_id, []) if t > now - timedelta(minutes=PIN_LOCK_MINUTES)]
    _reschedule_pin_fails[requester_id] = recent
    if len(recent) >= PIN_MAX_FAILS:
        raise HTTPException(status_code=429, detail=f"Demasiados PIN errados. Intenta de nuevo en {PIN_LOCK_MINUTES} minutos")
    pin = (pin or "").strip()
    if re.fullmatch(r"\d{4,5}", pin):
        users = await db.users.find(
            {"role": {"$in": roles or RESCHEDULE_PIN_ROLES}, "pin_hash": {"$exists": True, "$ne": None},
             "pin_len": PIN_LENGTH, "active": {"$ne": False}, "is_active": {"$ne": False}},
            {"_id": 0, "id": 1, "name": 1, "role": 1, "pin_hash": 1},
        ).to_list(200)
        # Primero el PIN de quien está reagendando
        users.sort(key=lambda u: u["id"] != requester_id)
        for u in users:
            if verify_password(pin, u["pin_hash"]):
                _reschedule_pin_fails.pop(requester_id, None)
                return u
    _reschedule_pin_fails[requester_id].append(now)
    left = PIN_MAX_FAILS - len(_reschedule_pin_fails[requester_id])
    raise HTTPException(status_code=400, detail=f"PIN incorrecto: usa el PIN {who}"
                        + (f" ({left} intento(s) más)" if 0 < left < PIN_MAX_FAILS else ""))


@api_router.post("/orders/{order_id}/reschedule")
async def reschedule_appointment(
    order_id: str,
    data: RescheduleAppointment,
    current_user: dict = Depends(require_roles([UserRole.ADMIN, UserRole.ASESOR, UserRole.COORDINADOR])),
):
    """Reasigna (pospone o adelanta) una cita agendada. La autoriza el PIN de un coordinador o de un asesor.

    - Actualiza date, time_slot y recalcula scheduled_time.
    - Envía correo con la cita actualizada al cliente.
    """
    order = await db.orders.find_one({"id": order_id}, {"_id": 0})
    if not order:
        raise HTTPException(status_code=404, detail="Orden no encontrada")
    if order.get("status") != OrderStatus.AGENDADO.value:
        raise HTTPException(
            status_code=400,
            detail=f"Solo se puede reasignar una cita en estado AGENDADO. Estado actual: {order.get('status')}",
        )

    # Autoriza el PIN de un coordinador o de un asesor
    authorizer = await _reschedule_authorizer(data.pin or data.password or "", current_user["id"])
    auth_role = "Coordinador" if authorizer["role"] == UserRole.COORDINADOR.value else "Asesor"

    # Parse new date
    try:
        new_date = datetime.strptime(data.new_date, "%Y-%m-%d").date()
    except Exception:
        raise HTTPException(status_code=400, detail="Fecha inválida (formato YYYY-MM-DD)")
    if order.get("is_postventa"):
        await _check_postventa_slot(data.new_date, data.new_time_slot, exclude_order_id=order_id)

    old_date = order.get("date")
    old_time = order.get("scheduled_time")
    old_slot = order.get("time_slot")

    # Recalcular scheduled_time (prioridad → hora actual Colombia; franja → queue position)
    if data.new_time_slot == "prioridad":
        col_now = get_colombia_time()
        new_scheduled_time = col_now.strftime("%H:%M")
        is_priority = True
    else:
        new_scheduled_time = await calculate_scheduled_time(data.new_date, data.new_time_slot)
        is_priority = False

    now = datetime.now(timezone.utc).isoformat()
    await db.orders.update_one(
        {"id": order_id},
        {"$set": {
            "date": data.new_date,
            "time_slot": data.new_time_slot,
            "scheduled_time": new_scheduled_time,
            "is_priority": is_priority,
            "rescheduled_at": now,
            "rescheduled_by": current_user["name"],
            "rescheduled_authorized_by": authorizer["name"],
            "reschedule_count": int(order.get("reschedule_count") or 0) + 1,
            "reschedule_history": [
                *(order.get("reschedule_history") or []),
                {
                    "from_date": old_date, "from_time": old_time, "from_slot": old_slot,
                    "to_date": data.new_date, "to_time": new_scheduled_time, "to_slot": data.new_time_slot,
                    "at": now, "by": current_user["name"],
                    "authorized_by": authorizer["name"], "authorized_role": auth_role,
                    "reason": data.reason,
                },
            ],
            "updated_at": now,
        }},
    )

    await log_order_history(
        order_id, "CITA_REAGENDADA",
        old_date or "", data.new_date,
        current_user["id"], current_user["name"],
        {"old_time": old_time, "new_time": new_scheduled_time, "reason": data.reason,
         "authorized_by": f"{authorizer['name']} ({auth_role})"},
    )

    # Enviar correo con la cita actualizada
    email_id = None
    if order.get("client_email"):
        try:
            order_after = await db.orders.find_one({"id": order_id}, {"_id": 0})
            html = build_appointment_confirmation_html(order_after, qr_cid="qr-code")
            email_id = await _send_email_with_attachments(
                order["client_email"],
                f"Cita reagendada · Nueva hora {new_scheduled_time} · #{order.get('order_code')} · PolarizadosYA!",
                html,
                [*appointment_qr_attachments(order.get("order_code", ""), cid="qr-code"), *brand_attachments()],
            )
        except Exception as e:
            logger.error(f"[reschedule-email] {e}")

    return {
        "message": "Cita reagendada",
        "authorized_by": authorizer["name"], "authorized_role": auth_role,
        "old_date": old_date, "old_time": old_time,
        "new_date": data.new_date, "new_time": new_scheduled_time,
        "email_sent": bool(email_id),
    }


class RealPlate(BaseModel):
    plate: str


@api_router.patch("/orders/{order_id}/plate")
async def set_real_plate(order_id: str, data: RealPlate,
                         current_user: dict = Depends(require_roles([UserRole.ADMIN, UserRole.ASESOR, UserRole.COORDINADOR]))):
    """Auto nuevo que llegó sin placa: se le pone la placa real cuando ya la tiene."""
    plate = (data.plate or "").strip().upper()
    if not re.fullmatch(r"[A-Z0-9]{6}", plate):
        raise HTTPException(status_code=400, detail="La placa debe tener 6 caracteres (solo letras y números)")
    order = await db.orders.find_one({"id": order_id}, {"_id": 0, "plate": 1, "sin_placa": 1})
    if not order:
        raise HTTPException(status_code=404, detail="Orden no encontrada")
    if not order.get("sin_placa"):
        raise HTTPException(status_code=400, detail="Esta orden ya tiene placa")
    await db.orders.update_one({"id": order_id}, {"$set": {"plate": plate, "sin_placa": False, "provisional_plate": order["plate"],
                                                           "updated_at": datetime.now(timezone.utc).isoformat()}})
    await db.payments.update_many({"order_id": order_id}, {"$set": {"plate": plate}})
    await log_order_history(order_id, "PLACA_ASIGNADA", order["plate"], plate, current_user["id"], current_user["name"], {})
    return {"message": f"Placa {plate} asignada", "plate": plate}


@api_router.patch("/orders/{order_id}/client-email")
async def update_client_email(
    order_id: str,
    data: UpdateClientEmail,
    current_user: dict = Depends(require_roles([UserRole.ADMIN, UserRole.FACTURACION, UserRole.ASESOR])),
):
    """Actualiza el correo del cliente en la orden y propaga a todas sus órdenes históricas."""
    email = (data.client_email or "").strip()
    if not email or "@" not in email:
        raise HTTPException(status_code=400, detail="Correo inválido")
    order = await db.orders.find_one({"id": order_id}, {"_id": 0})
    if not order:
        raise HTTPException(status_code=404, detail="Orden no encontrada")
    now = datetime.now(timezone.utc).isoformat()
    await db.orders.update_one({"id": order_id}, {"$set": {"client_email": email, "updated_at": now}})
    # Propagate to all orders of same client (by name+cedula)
    query_or = []
    if order.get("client_cedula"):
        query_or.append({"client_cedula": order["client_cedula"]})
    if order.get("client_name"):
        query_or.append({"client_name": order["client_name"]})
    if query_or:
        await db.orders.update_many(
            {"$or": query_or, "id": {"$ne": order_id}},
            {"$set": {"client_email": email, "updated_at": now}},
        )
    return {"message": "Correo actualizado", "client_email": email}


@api_router.get("/orders/{order_id}/invoice-pdf")
async def download_invoice_pdf(
    order_id: str,
    current_user: dict = Depends(require_roles([UserRole.ADMIN, UserRole.FACTURACION, UserRole.ASESOR])),
):
    """Devuelve el PDF de la Factura Electrónica (MOCK) generada."""
    order = await db.orders.find_one({"id": order_id}, {"_id": 0})
    if not order:
        raise HTTPException(status_code=404, detail="Orden no encontrada")
    if not order.get("invoice_number"):
        raise HTTPException(status_code=400, detail="La factura aún no ha sido generada")
    pdf_bytes = build_mock_invoice(order, order["invoice_number"])
    from fastapi.responses import Response
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="factura_{order["invoice_number"]}.pdf"'
        },
    )


@api_router.post("/orders/{order_id}/send-invoice-email")
async def send_invoice_email(
    order_id: str,
    current_user: dict = Depends(require_roles([UserRole.ADMIN, UserRole.FACTURACION, UserRole.ASESOR])),
):
    """Envía una Factura Electrónica MOCK por correo. TODO: reemplazar con Siigo real.

    Requisito: el usuario debe haber aplicado retención (o marcado 'no aplica') antes.
    """
    order = await db.orders.find_one({"id": order_id}, {"_id": 0})
    if not order:
        raise HTTPException(status_code=404, detail="Orden no encontrada")
    if not order.get("client_email"):
        raise HTTPException(status_code=400, detail="El cliente no tiene correo registrado")
    if not order.get("retention_applied"):
        raise HTTPException(
            status_code=400,
            detail="Debes aplicar retención (o marcarla como 'no aplica') antes de enviar la factura."
        )

    # Numeración simulada tipo Siigo
    invoice_number = order.get("invoice_number") or f"MOCK-FE-{datetime.now(timezone.utc).strftime('%Y%m%d')}-{order.get('order_code','')}"
    pdf_bytes = build_mock_invoice(order, invoice_number)

    html = build_invoice_html(order, invoice_number, is_mock=True)
    email_id = await _send_email_with_attachments(
        order["client_email"],
        f"Tu factura electrónica {invoice_number} · PolarizadosYA!",
        html,
        [_pdf_attachment(f"factura_{invoice_number}.pdf", pdf_bytes), *brand_attachments()],
    )
    now = datetime.now(timezone.utc).isoformat()
    await db.orders.update_one(
        {"id": order_id},
        {"$set": {
            "invoice_number": invoice_number,
            "invoice_sent_at": now,
            "invoice_sent_by": current_user["id"],
            "invoice_sent_by_name": current_user["name"],
            "updated_at": now,
        }},
    )
    await log_order_history(
        order_id, "FACTURA_ENVIADA",
        order.get("status", ""), order.get("status", ""),
        current_user["id"], current_user["name"],
        {"invoice_number": invoice_number, "email_id": email_id},
    )
    return {"message": "Factura enviada (MOCK)", "invoice_number": invoice_number, "email_id": email_id}


@api_router.post("/orders/{order_id}/send-ingreso-receipt")
async def send_ingreso_receipt(
    order_id: str,
    current_user: dict = Depends(require_roles([UserRole.ADMIN, UserRole.ASESOR, UserRole.COORDINADOR])),
):
    """Reenvía el recibo de ingreso (PDF firmado + fotos 360°)."""
    order = await db.orders.find_one({"id": order_id}, {"_id": 0})
    if not order:
        raise HTTPException(status_code=404, detail="Orden no encontrada")
    if not order.get("client_email"):
        raise HTTPException(status_code=400, detail="El cliente no tiene correo registrado")

    pdf_bytes = build_ingreso_receipt(order)

    attachments = [_pdf_attachment(f"recibo_ingreso_{order.get('order_code')}.pdf", pdf_bytes)]
    attachments.extend(brand_attachments())
    # Adjuntar fotos 360 (limitar a 8 para no exceder ~25MB)
    photos = (order.get("inspection_photos") or [])[:8]
    for i, ph in enumerate(photos, start=1):
        att = _photo_attachment(f"revision_360_{i}.jpg", ph)
        if att:
            attachments.append(att)
    front = order.get("profile_photo_url")
    front_att = _photo_attachment("foto_frontal.jpg", front) if front else None
    if front_att:
        attachments.insert(1, front_att)

    photo_count = len(photos) + (1 if front_att else 0)
    html = build_ingreso_html(order, pdf_attached=True, photo_count=photo_count)
    email_id = await _send_email_with_attachments(
        order["client_email"],
        f"¡Recibo de ingreso! #{order.get('order_code')} · PolarizadosYA!",
        html,
        attachments,
    )
    return {"message": "Recibo enviado", "email_id": email_id, "photos": len(photos)}


# ============================================================
# SEED de orden de prueba para probar Pagos / Facturación / Salida
# ============================================================
@api_router.post("/seed/test-orders")
async def seed_test_orders(current_user: dict = Depends(require_roles([UserRole.ADMIN], strict=True))):
    """Crea unas órdenes de prueba en distintos estados para poblar Pagos, Facturación y Salida."""
    now = datetime.now(timezone.utc).isoformat()
    samples = [
        {
            "client_name": "Carlos Pérez", "client_cedula": "1023456789",
            "client_phone": "3001112233", "client_email": None,
            "plate": "ABC123", "brand": "Mazda", "model": "CX-5",
            "final_value": 900000, "amount_paid": 300000,
            "status": OrderStatus.SERVICIO_COMPLETADO.value,
            "payment_method": "efectivo", "requires_invoice": False,
        },
        {
            "client_name": "Laura Gómez", "client_cedula": "52912345",
            "client_phone": "3145556677", "client_email": None,
            "plate": "XYZ789", "brand": "Toyota", "model": "Corolla",
            "final_value": 1200000, "amount_paid": 1200000,
            "status": OrderStatus.TERMINADO_PAGADO.value,
            "payment_method": "tarjeta", "requires_invoice": True,
            "ready_for_delivery": True,
        },
        {
            "client_name": "Andrés Rojas", "client_cedula": "80123456",
            "client_phone": "3009998877", "client_email": None,
            "plate": "GHI456", "brand": "Renault", "model": "Duster",
            "final_value": 650000, "amount_paid": 0,
            "status": OrderStatus.INGRESADO.value,
            "payment_method": "transferencia", "requires_invoice": True,
        },
    ]
    created = []
    for s in samples:
        exists = await db.orders.find_one({"plate": s["plate"], "client_cedula": s["client_cedula"]}, {"_id": 0})
        if exists:
            continue
        oid = str(uuid.uuid4())
        code = f"OT-{''.join(random.choices(string.ascii_uppercase + string.digits, k=6))}"
        doc = {
            "id": oid, "order_code": code, "qr_code": "",
            "client_name": s["client_name"], "client_phone": s["client_phone"],
            "client_email": s.get("client_email"), "client_cedula": s["client_cedula"],
            "plate": s["plate"], "brand": s["brand"], "model": s["model"],
            "date": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
            "time_slot": "seed", "services": [{"service": "Polarizado Ceramic i3", "price": s["final_value"]}],
            "negotiated_value": s["final_value"], "final_value": s["final_value"],
            "amount_paid": s.get("amount_paid", 0),
            "status": s["status"], "signature_url": None, "risk_agreement_accepted": True,
            "ingreso_at": now, "inspection_photos": [],
            "assigned_technician_id": None, "assigned_technician_name": None,
            "payment_method": s.get("payment_method"),
            "requires_invoice": s.get("requires_invoice", False),
            "profile_photo_url": None,
            "route_slots": [], "route_rule_id": None, "route_rule_name": None,
            "service_completed_at": now if s["status"] in (OrderStatus.SERVICIO_COMPLETADO.value, OrderStatus.TERMINADO_PAGADO.value) else None,
            "ready_for_delivery": s.get("ready_for_delivery", False),
            "created_by": current_user["id"], "created_by_name": current_user["name"],
            "created_by_role": current_user["role"],
            "created_at": now, "updated_at": now,
        }
        await db.orders.insert_one(doc)
        created.append({"id": oid, "order_code": code, "plate": s["plate"]})
    return {"created": created, "count": len(created)}


# ============================================================
# CUTTING CATALOG · Promedios y materiales
# ============================================================

@api_router.get("/cutting/materials-catalog")
async def get_materials_catalog(current_user: dict = Depends(get_current_user)):
    """Catálogo de materiales agrupados en 3 categorías + rollos físicos."""
    return {
        "material_1": MATERIALS_CATALOG["material_1"],
        "material_2": MATERIALS_CATALOG["material_2"],
        "material_3": MATERIALS_CATALOG["material_3"],
        "rolls": ROLLS_LIST,
        "groups": CUTTING_REFERENCE_GROUPS,
        "default_roll_meters": DEFAULT_ROLL_METERS,
    }


@api_router.get("/cutting/car-average")
async def get_car_average(
    brand: Optional[str] = None,
    model: Optional[str] = None,
    current_user: dict = Depends(get_current_user),
):
    """Promedio de material (m) para una marca+modelo. Devuelve null si no hay match."""
    if not brand and not model:
        return {"found": False, "brand": brand, "model": model, "promedio_m": None}
    row = lookup_car_average(brand or "", model or "")
    if not row:
        return {"found": False, "brand": brand, "model": model, "promedio_m": None}
    return {
        "found": True,
        "brand": row["brand"],
        "model": row["model"],
        "promedio_m": row["promedio_m"],
    }


@api_router.get("/cutting/car-averages")
async def list_car_averages(current_user: dict = Depends(get_current_user)):
    """Listado completo de marcas+modelos con promedio (útil para autocompletar en UI)."""
    return CAR_AVERAGES


@api_router.post("/seed/cutting-catalog")
async def seed_cutting_catalog(current_user: dict = Depends(require_roles([UserRole.ADMIN], strict=True))):
    """Carga los rollos del xlsx al inventario. Skip si ya existe por nombre (case-insensitive)."""
    existing = await db.inventory.find({}, {"_id": 0, "name": 1}).to_list(2000)
    existing_names = {(i.get("name") or "").strip().lower() for i in existing}
    created = []
    skipped = []
    now = datetime.now(timezone.utc).isoformat()
    for roll_name in ROLLS_LIST:
        key = roll_name.strip().lower()
        if key in existing_names:
            skipped.append(roll_name)
            continue
        item = {
            "id": str(uuid.uuid4()),
            "name": roll_name,
            "type": "rollo",
            "tipo_rollo": roll_name,
            "total_amount": 0,
            "unit": "m",
            "sede_id": None,
            "created_at": now,
            "updated_at": now,
            "created_by": current_user["id"],
            "created_by_name": current_user["name"],
        }
        await db.inventory.insert_one(item)
        item.pop("_id", None)
        created.append(roll_name)
        existing_names.add(key)
    return {
        "created_count": len(created),
        "skipped_count": len(skipped),
        "created": created,
        "skipped": skipped,
    }


# ==================== DISCOUNT CODES ENDPOINTS ====================
def _require_discount_admin(password: str):
    if not DISCOUNT_ADMIN_PASSWORD or not password or password.strip() != DISCOUNT_ADMIN_PASSWORD:
        raise HTTPException(status_code=403, detail="Contraseña de administración inválida")

def _public_discount_doc(doc: dict) -> dict:
    """Serializa un documento de código quitando _id."""
    if not doc:
        return doc
    out = {k: v for k, v in doc.items() if k != "_id"}
    out["expired"] = _is_discount_expired(doc)
    out["exhausted"] = _is_discount_exhausted(doc)
    out.setdefault("kind", "codigo")
    return out

@api_router.post("/discount-codes/admin/verify")
async def discount_admin_verify(data: DiscountAdminAuth, current_user: dict = Depends(require_roles([UserRole.ADMIN, UserRole.ASESOR, UserRole.FACTURACION]))):
    """Verifica la contraseña de administración de códigos (william123)."""
    _require_discount_admin(data.admin_password)
    return {"ok": True}

@api_router.get("/discount-codes")
async def list_discount_codes(
    include_inactive: bool = True,
    current_user: dict = Depends(require_roles([UserRole.ADMIN, UserRole.ASESOR, UserRole.FACTURACION]))
):
    q = {} if include_inactive else {"active": True}
    docs = await db.discount_codes.find(q, {"_id": 0}).sort("created_at", -1).to_list(500)
    return [_public_discount_doc(d) for d in docs]

@api_router.post("/discount-codes")
async def create_discount_code(
    data: DiscountCodeCreate,
    current_user: dict = Depends(require_roles([UserRole.ADMIN, UserRole.ASESOR, UserRole.FACTURACION]))
):
    _require_discount_admin(data.admin_password)
    code = _normalize_code(data.code)
    if not code:
        raise HTTPException(status_code=400, detail="El código no puede estar vacío")
    if (data.discount_type or "").lower() not in ("percentage", "fixed"):
        raise HTTPException(status_code=400, detail="discount_type debe ser 'percentage' o 'fixed'")
    if data.discount_value is None or float(data.discount_value) <= 0:
        raise HTTPException(status_code=400, detail="El valor del descuento debe ser mayor a 0")
    if data.discount_type.lower() == "percentage" and float(data.discount_value) > 100:
        raise HTTPException(status_code=400, detail="El porcentaje no puede ser mayor a 100")
    if data.expires_at:
        try:
            datetime.strptime(data.expires_at, "%Y-%m-%d")
        except Exception:
            raise HTTPException(status_code=400, detail="Formato de fecha inválido (use YYYY-MM-DD)")
    kind = (data.kind or "codigo").lower()
    if kind not in DISCOUNT_KINDS:
        raise HTTPException(status_code=400, detail="kind debe ser 'cupon' o 'codigo'")
    if data.max_uses is not None and data.max_uses < 1:
        raise HTTPException(status_code=400, detail="El límite de usos debe ser al menos 1")
    existing = await db.discount_codes.find_one({"code": code})
    if existing:
        raise HTTPException(status_code=409, detail=f"El código {code} ya existe")
    now = datetime.now(timezone.utc).isoformat()
    doc = {
        "id": str(uuid.uuid4()),
        "code": code,
        "discount_type": data.discount_type.lower(),
        "discount_value": float(data.discount_value),
        "expires_at": data.expires_at,
        "active": bool(data.active),
        "notes": data.notes,
        "kind": kind,
        "max_uses": data.max_uses,
        "usage_count": 0,
        "last_used_at": None,
        "created_at": now,
        "created_by": current_user["id"],
        "created_by_name": current_user.get("name") or current_user.get("email"),
        "updated_at": None,
    }
    await db.discount_codes.insert_one(doc)
    return _public_discount_doc(doc)

@api_router.patch("/discount-codes/{code_id}")
async def update_discount_code(
    code_id: str,
    data: DiscountCodeUpdate,
    current_user: dict = Depends(require_roles([UserRole.ADMIN, UserRole.ASESOR, UserRole.FACTURACION]))
):
    _require_discount_admin(data.admin_password)
    existing = await db.discount_codes.find_one({"id": code_id}, {"_id": 0})
    if not existing:
        raise HTTPException(status_code=404, detail="Código no encontrado")
    update: Dict[str, Any] = {"updated_at": datetime.now(timezone.utc).isoformat()}
    if data.discount_type is not None:
        if data.discount_type.lower() not in ("percentage", "fixed"):
            raise HTTPException(status_code=400, detail="discount_type inválido")
        update["discount_type"] = data.discount_type.lower()
    if data.discount_value is not None:
        if float(data.discount_value) <= 0:
            raise HTTPException(status_code=400, detail="El valor debe ser mayor a 0")
        update["discount_value"] = float(data.discount_value)
    if data.expires_at is not None:
        if data.expires_at == "":
            update["expires_at"] = None
        else:
            try:
                datetime.strptime(data.expires_at, "%Y-%m-%d")
            except Exception:
                raise HTTPException(status_code=400, detail="Formato de fecha inválido (use YYYY-MM-DD)")
            update["expires_at"] = data.expires_at
    if data.active is not None:
        update["active"] = bool(data.active)
    if data.notes is not None:
        update["notes"] = data.notes
    if data.kind is not None:
        if data.kind.lower() not in DISCOUNT_KINDS:
            raise HTTPException(status_code=400, detail="kind debe ser 'cupon' o 'codigo'")
        update["kind"] = data.kind.lower()
    if data.max_uses is not None:
        if data.max_uses < 0:
            raise HTTPException(status_code=400, detail="El límite de usos no puede ser negativo")
        update["max_uses"] = data.max_uses or None
    if data.discount_value is not None and update.get("discount_type", existing.get("discount_type")) == "percentage" \
            and float(data.discount_value) > 100:
        raise HTTPException(status_code=400, detail="El porcentaje no puede ser mayor a 100")
    await db.discount_codes.update_one({"id": code_id}, {"$set": update})
    doc = await db.discount_codes.find_one({"id": code_id}, {"_id": 0})
    return _public_discount_doc(doc)

@api_router.delete("/discount-codes/{code_id}")
async def delete_discount_code(
    code_id: str,
    admin_password: str,
    current_user: dict = Depends(require_roles([UserRole.ADMIN, UserRole.ASESOR, UserRole.FACTURACION]))
):
    _require_discount_admin(admin_password)
    res = await db.discount_codes.delete_one({"id": code_id})
    if res.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Código no encontrado")
    return {"ok": True}

@api_router.get("/discount-codes/validate")
async def validate_discount_code(
    code: str,
    subtotal: float = 0.0,
    current_user: dict = Depends(get_current_user),
):
    """Valida un código y devuelve el monto a descontar sobre un subtotal."""
    doc = await db.discount_codes.find_one({"code": _normalize_code(code)}, {"_id": 0})
    if not doc:
        raise HTTPException(status_code=404, detail="Código no encontrado")
    if not doc.get("active", True):
        raise HTTPException(status_code=400, detail="El código está inactivo")
    if _is_discount_expired(doc):
        raise HTTPException(status_code=400, detail="El código está vencido")
    if _is_discount_exhausted(doc):
        raise HTTPException(status_code=400, detail="El código ya alcanzó su límite de usos")
    amount = _compute_discount_amount(subtotal, doc.get("discount_type"), doc.get("discount_value"))
    return {
        "code": doc.get("code"),
        "discount_type": doc.get("discount_type"),
        "discount_value": doc.get("discount_value"),
        "expires_at": doc.get("expires_at"),
        "discount_amount": amount,
        "new_total": round(max(float(subtotal or 0) - amount, 0), 2),
    }


# Include router and configure CORS
app.include_router(api_router)

app.add_middleware(
    CORSMiddleware,
    allow_credentials=True,
    allow_origins=os.environ.get('CORS_ORIGINS', '*').split(','),
    allow_methods=["*"],
    allow_headers=["*"],
)

@app.on_event("startup")
async def backfill_checkin_by():
    """Completa el asesor del check-in en órdenes antiguas usando el historial (INGRESO_APROBADO)."""
    try:
        pending = await db.orders.find(
            {"ingreso_at": {"$ne": None}, "checkin_by_name": None}, {"_id": 0, "id": 1}
        ).to_list(5000)
        for o in pending:
            h = await db.order_history.find_one(
                {"order_id": o["id"], "action": "INGRESO_APROBADO"}, {"_id": 0}, sort=[("created_at", -1)]
            )
            if h and h.get("changed_by_name"):
                await db.orders.update_one(
                    {"id": o["id"]},
                    {"$set": {"checkin_by_id": h.get("changed_by_id"), "checkin_by_name": h["changed_by_name"]}},
                )
    except Exception as e:
        logging.getLogger(__name__).warning(f"No se pudo completar checkin_by en órdenes antiguas: {e}")

@app.on_event("startup")
async def rolls_per_reference_once():
    """Una sola vez: 1 rollo por referencia en el stock de corte (para pruebas) y 1 en bodega."""
    from pymongo.errors import DuplicateKeyError
    try:
        await db.migrations.insert_one({"_id": "rolls_corte_y_bodega_2026_10_31",
                                        "started_at": datetime.now(timezone.utc).isoformat()})
    except DuplicateKeyError:
        return
    try:
        result = await _ensure_rolls_per_reference("sistema", "Sistema")
        await db.migrations.update_one({"_id": "rolls_corte_y_bodega_2026_10_31"},
                                       {"$set": {"finished_at": datetime.now(timezone.utc).isoformat(), "message": result["message"]}})
        logging.getLogger(__name__).info(f"[rollos] {result['message']}")
    except Exception as e:
        await db.migrations.delete_one({"_id": "rolls_corte_y_bodega_2026_10_31"})
        logging.getLogger(__name__).warning(f"No se pudieron preparar los rollos por referencia: {e}")

ASWF_RENAME_MIGRATION = "rename_aswf_huper_optik_2026_11_03"

@app.on_event("startup")
async def rename_aswf_to_huper_optik_once():
    """Una sola vez: las referencias de rollo "ASWF ..." pasan a llamarse "HÜPER OPTIK ..." en el inventario
    y en las piezas reutilizables (el historial de órdenes ya cortadas conserva el nombre con que se registró)."""
    from pymongo.errors import DuplicateKeyError
    try:
        await db.migrations.insert_one({"_id": ASWF_RENAME_MIGRATION, "started_at": datetime.now(timezone.utc).isoformat()})
    except DuplicateKeyError:
        return
    def renamed(fields):
        return [{"$set": {f: {"$cond": [{"$eq": [{"$type": f"${f}"}, "string"]},
                                        {"$replaceAll": {"input": f"${f}", "find": "ASWF", "replacement": "HÜPER OPTIK"}},
                                        f"${f}"]} for f in fields}}]
    try:
        inv_fields = ["nombre", "name", "tipo_rollo", "grupo_corte"]
        inv = await db.inventory.update_many({"$or": [{f: {"$regex": "ASWF"}} for f in inv_fields]}, renamed(inv_fields))
        pieces = await db.reusable_pieces.update_many(
            {"$or": [{f: {"$regex": "ASWF"}} for f in ("referencia", "grupo")]}, renamed(["referencia", "grupo"]))
        message = f"{inv.modified_count} artículo(s) de inventario y {pieces.modified_count} pieza(s) renombrados a HÜPER OPTIK"
        await db.migrations.update_one({"_id": ASWF_RENAME_MIGRATION},
                                       {"$set": {"finished_at": datetime.now(timezone.utc).isoformat(), "message": message}})
        logging.getLogger(__name__).info(f"[rollos] {message}")
    except Exception as e:
        await db.migrations.delete_one({"_id": ASWF_RENAME_MIGRATION})
        logging.getLogger(__name__).warning(f"No se pudieron renombrar las referencias ASWF: {e}")

# ==================== SERVICIOS DE PRUEBA EN CORTE ====================
TEST_CUTTING_SEED = "test_cutting_orders_2026_11_10"
TEST_CUTTING_ORDERS = [
    # (placa, marca, modelo, servicio, descripción, precio, medidas cm por zona; None = no aplica)
    ("PRB101", "Mazda", "CX-30", "nanooptik", "Polarizado - Nanooptik", 650000,
     {"panoramico": 160, "trasero": 140, "laterales_delanteros": (120, 2), "laterales_traseros": (130, 4), "sunroof": None}),
    ("PRB102", "Toyota", "Corolla Cross", "black_ceramic_autobahn", "Polarizado - Black Ceramic Autobahn", 900000,
     {"panoramico": 170, "trasero": 150, "laterales_delanteros": (125, 2), "laterales_traseros": (135, 4), "sunroof": 90}),
    ("PRB103", "Renault", "Duster", "ceramic_i3_autobahn", "Polarizado - Ceramic i3 Autobahn", 1100000,
     {"panoramico": None, "trasero": 145, "laterales_delanteros": (118, 2), "laterales_traseros": (128, 4), "sunroof": None}),
    ("PRB104", "Kia", "Sportage", "micras_300", "Ultrasecure - 300 Micras", 1200000,
     {"panoramico": 175, "trasero": 155, "laterales_delanteros": (122, 2), "laterales_traseros": (132, 4), "sunroof": None}),
    ("PRB105", "Chevrolet", "Tracker", "huperoptik", "Polarizado - Huperoptik", 1000000,
     {"panoramico": 165, "trasero": 148, "laterales_delanteros": (121, 2), "laterales_traseros": None, "sunroof": None}),
]
# Segunda tanda de pruebas (11-nov-2026)
TEST_CUTTING_SEED_2 = "test_cutting_orders_2026_11_11"
TEST_CUTTING_ORDERS_2 = [
    ("PRB106", "Nissan", "Kicks", "nanooptik", "Polarizado - Nanooptik", 650000,
     {"panoramico": 158, "trasero": 138, "laterales_delanteros": (119, 2), "laterales_traseros": (127, 4), "sunroof": None}),
    ("PRB107", "Volkswagen", "T-Cross", "huperoptik", "Polarizado - Huperoptik", 1000000,
     {"panoramico": 162, "trasero": 142, "laterales_delanteros": (120, 2), "laterales_traseros": (129, 4), "sunroof": 85}),
    ("PRB108", "Hyundai", "Tucson", "black_ceramic_autobahn", "Polarizado - Black Ceramic Autobahn", 900000,
     {"panoramico": 172, "trasero": 152, "laterales_delanteros": (124, 2), "laterales_traseros": (134, 4), "sunroof": None}),
    ("PRB109", "Toyota", "Fortuner", "micras_300", "Ultrasecure - 300 Micras", 1200000,
     {"panoramico": 178, "trasero": 158, "laterales_delanteros": (126, 2), "laterales_traseros": (138, 4), "sunroof": None}),
    ("PRB110", "Suzuki", "Swift", "ceramic_i3_autobahn", "Polarizado - Ceramic i3 Autobahn", 1100000,
     {"panoramico": 150, "trasero": 130, "laterales_delanteros": (115, 2), "laterales_traseros": (122, 2), "sunroof": None}),
]
TEST_CUTTING_SEEDS = {TEST_CUTTING_SEED: TEST_CUTTING_ORDERS, TEST_CUTTING_SEED_2: TEST_CUTTING_ORDERS_2}


async def _create_test_cutting_orders(seed: str = TEST_CUTTING_SEED, orders: list = TEST_CUTTING_ORDERS, first: int = 1) -> int:
    """5 vehículos de PRUEBA en corte, con técnicos asignados (si hay) y medidas del técnico confirmadas."""
    now = datetime.now(timezone.utc).isoformat()
    today = get_colombia_time().strftime("%Y-%m-%d")
    techs = await db.users.find({"role": UserRole.TECNICO.value, "is_active": {"$ne": False}},
                                {"_id": 0, "id": 1, "name": 1}).sort("name", 1).to_list(20)
    created = 0
    for i, (plate, brand, model, svc_id, desc, price, zones) in enumerate(orders):
        if await db.orders.find_one({"plate": plate, "test_seed": seed}, {"_id": 1}):
            continue
        pair = [techs[(2 * i) % len(techs)], techs[(2 * i + 1) % len(techs)]] if techs else []
        pair = list({t["id"]: t for t in pair}.values())
        measures = {}
        for key, val in zones.items():
            if val is None:
                measures[key] = {"aplica": False}
            elif isinstance(val, tuple):
                measures[key] = {"aplica": True, "medida_cm": float(val[0]), "piezas": val[1]}
            else:
                measures[key] = {"aplica": True, "medida_cm": float(val)}
        code = generate_order_code()
        order_id = str(uuid.uuid4())
        await db.orders.insert_one({
            "id": order_id, "order_code": code, "qr_code": generate_qr_code(code),
            "client_name": f"PRUEBA Corte {first + i}", "client_phone": "3000000000", "client_email": None, "client_cedula": None,
            "plate": plate, "brand": brand, "model": model, "year": None, "color": None,
            "date": today, "time_slot": "franja_1", "scheduled_time": f"{8 + i:02d}:30", "is_priority": False,
            "services": [{"service": svc_id, "price": price, "description": desc, "parts": [], "extras": []}],
            "negotiated_value": price, "final_value": price, "requires_invoice": False, "payment_method": "efectivo",
            "status": OrderStatus.EN_CORTE.value, "cutting_status": None,
            "notes": "SERVICIO DE PRUEBA para practicar el corte. Se puede quitar desde Corte de Piezas.",
            "ingreso_at": now, "checkin_by_name": "Prueba", "risk_agreement_accepted": True,
            "inspection_photos": [], "inspection_at": now,
            "assigned_technicians": [{"id": t["id"], "name": t["name"], "services": ["polarizado"] if "micras" not in svc_id else ["ultrasecure"]} for t in pair],
            "assigned_technician_id": pair[0]["id"] if pair else None, "assigned_technician_name": pair[0]["name"] if pair else None,
            "assigned_technician_2_id": pair[1]["id"] if len(pair) > 1 else None,
            "assigned_technician_2_name": pair[1]["name"] if len(pair) > 1 else None,
            "service_time_minutes": 120, "assigned_at": now,
            "tech_measurements": {**measures, "notes": "Medidas de prueba", "confirmed_at": now,
                                  "confirmed_by_id": pair[0]["id"] if pair else None,
                                  "confirmed_by_name": pair[0]["name"] if pair else "Técnico de prueba"},
            "is_postventa": False, "is_test": True, "test_seed": seed,
            "created_by": "sistema", "created_by_name": "Sistema (prueba)", "created_by_role": "sistema",
            "created_at": now, "updated_at": now,
        })
        created += 1
    return created


@app.on_event("startup")
async def create_test_cutting_orders_once():
    """Una sola vez por tanda: 5 servicios de PRUEBA encolados en corte con las medidas del técnico."""
    from pymongo.errors import DuplicateKeyError
    for n_batch, (seed, orders) in enumerate(TEST_CUTTING_SEEDS.items()):
        try:
            await db.migrations.insert_one({"_id": seed, "started_at": datetime.now(timezone.utc).isoformat()})
        except DuplicateKeyError:
            continue
        try:
            n = await _create_test_cutting_orders(seed, orders, first=1 + 5 * n_batch)
            await db.migrations.update_one({"_id": seed}, {"$set": {
                "finished_at": datetime.now(timezone.utc).isoformat(), "message": f"{n} servicio(s) de prueba en corte"}})
            logging.getLogger(__name__).info(f"[corte] {n} servicio(s) de prueba creados en corte ({seed})")
        except Exception as e:
            await db.migrations.delete_one({"_id": seed})
            logging.getLogger(__name__).warning(f"No se pudieron crear los servicios de prueba en corte ({seed}): {e}")


# ==================== SERVICIOS DE PRUEBA PARA TÉCNICOS ====================
TEST_TECH_SEED = "test_tech_orders_2026_11_12"
_ALL_WINDOWS = ["panoramico", "vidrio_piloto", "vidrio_copiloto", "vidrio_trasero_piloto", "vidrio_trasero_copiloto", "luneta"]
_PCT = {"panoramico": "50%", "vidrio_piloto": "20%", "vidrio_copiloto": "20%",
        "vidrio_trasero_piloto": "5%", "vidrio_trasero_copiloto": "5%", "luneta": "5%"}
TEST_TECH_ORDERS = [
    # (placa, marca, modelo, área, servicio)
    ("PRB201", "Mazda", "3", "polarizado", {"service": "nanooptik", "description": "Polarizado - Nanooptik", "price": 650000}),
    ("PRB202", "Kia", "Picanto", "polarizado", {"service": "huperoptik", "description": "Polarizado - Huperoptik", "price": 1000000}),
    ("PRB203", "Renault", "Koleos", "polarizado", {"service": "black_ceramic_autobahn", "description": "Polarizado - Black Ceramic Autobahn", "price": 900000}),
    ("PRB204", "Chevrolet", "Onix", "polarizado", {"service": "ceramic_i3_autobahn", "description": "Polarizado - Ceramic i3 Autobahn", "price": 1100000}),
    ("PRB205", "BMW", "X3", "ppf", {"service": "ppf_full_body", "description": "PPF - Full Body", "price": 9000000,
                                     "ppf_scope": "full", "ppf_finish": "brillante"}),
    ("PRB206", "Toyota", "RAV4", "ppf", {"service": "ppf_partes", "description": "PPF - Partes / Piezas", "price": 1800000,
                                         "ppf_scope": "partes", "ppf_finish": "brillante", "ppf_zones": ["exterior"],
                                         "ppf_parts": ["Manijas", "Espejos", "Farolas", "Stops"],
                                         "ppf_parts_description": "Exterior: Manijas, Espejos, Farolas, Stops"}),
    ("PRB207", "Audi", "Q5", "ppf", {"service": "ppf_partes", "description": "PPF - Partes / Piezas", "price": 2200000,
                                     "ppf_scope": "partes", "ppf_finish": "mate", "ppf_zones": ["exterior"],
                                     "ppf_parts": ["Persiana", "Boomerang delantero", "Estribos"],
                                     "ppf_parts_description": "Exterior: Persiana, Boomerang delantero, Estribos"}),
    ("PRB208", "Toyota", "Prado", "ultrasecure", {"service": "micras_300", "description": "Ultrasecure - 300 Micras", "price": 1200000,
                                                  "film": "black_ceramic", "film_label": "Black Ceramic"}),
    ("PRB209", "Ford", "Explorer", "ultrasecure", {"service": "micras_300", "description": "Ultrasecure - 300 Micras", "price": 1200000,
                                                   "film": "nano", "film_label": "Nano"}),
    ("PRB210", "Mercedes-Benz", "GLC", "ultrasecure", {"service": "micras_300", "description": "Ultrasecure - 300 Micras", "price": 1200000,
                                                       "film": "huperoptik", "film_label": "HÜPER OPTIK"}),
]


async def _create_test_tech_orders(seed: str = TEST_TECH_SEED, orders: list = TEST_TECH_ORDERS,
                                   techs: Optional[list] = None, client_prefix: str = "PRUEBA Técnico",
                                   stage: str = "instalacion") -> int:
    """stage: "instalacion" = ya cortado, listo para instalar; "medidas" = en corte esperando las medidas del técnico."""
    """10 servicios de PRUEBA (polarizado, PPF y Ultrasecure) ya cortados y en cola de instalación, repartidos entre todos los técnicos."""
    now = datetime.now(timezone.utc).isoformat()
    today = get_colombia_time().strftime("%Y-%m-%d")
    if techs is None:
        techs = await db.users.find({"role": UserRole.TECNICO.value, "is_active": {"$ne": False}},
                                    {"_id": 0, "id": 1, "name": 1}).sort("name", 1).to_list(200)
    created = 0
    for i, (plate, brand, model, area, svc) in enumerate(orders):
        if await db.orders.find_one({"plate": plate, "test_seed": seed}, {"_id": 1}):
            continue
        pair = [techs[i % len(techs)], techs[(i + 1) % len(techs)]] if techs else []
        pair = list({t["id"]: t for t in pair}.values())
        service = {**svc, "extras": []}
        if area in ("polarizado", "ultrasecure"):
            service.update({"parts": list(_ALL_WINDOWS), "part_percentages": dict(_PCT)})
        else:
            service["parts"] = []
        code = generate_order_code()
        await db.orders.insert_one({
            "id": str(uuid.uuid4()), "order_code": code, "qr_code": generate_qr_code(code),
            "client_name": f"{client_prefix} {i + 1}", "client_phone": "3000000000", "client_email": None, "client_cedula": None,
            "plate": plate, "brand": brand, "model": model, "year": None, "color": None,
            "vehicle_type": "camioneta" if model in ("Koleos", "RAV4", "Q5", "Prado", "Explorer", "GLC", "X3") else "auto",
            "date": today, "time_slot": "franja_1", "scheduled_time": f"{8 + i % 9:02d}:00", "is_priority": False,
            "services": [service], "negotiated_value": svc["price"], "final_value": svc["price"],
            "requires_invoice": False, "payment_method": "efectivo",
            **({"status": OrderStatus.EN_CORTE.value, "cutting_status": "pendiente"} if stage == "medidas" else
               {"status": OrderStatus.ASIGNADO.value, "cutting_status": "completado", "cutting_completed_at": now}),
            "notes": "SERVICIO DE PRUEBA para practicar la instalación. Se puede quitar con 'Quitar pruebas' en Corte de Piezas.",
            "ingreso_at": now, "checkin_by_name": "Prueba", "risk_agreement_accepted": True,
            "inspection_photos": [], "inspection_at": now,
            "assigned_technicians": [{"id": t["id"], "name": t["name"], "services": [area]} for t in pair],
            "assigned_technician_id": pair[0]["id"] if pair else None, "assigned_technician_name": pair[0]["name"] if pair else None,
            "assigned_technician_2_id": pair[1]["id"] if len(pair) > 1 else None,
            "assigned_technician_2_name": pair[1]["name"] if len(pair) > 1 else None,
            "service_time_minutes": 180 if area == "ppf" else 120, "assigned_at": now,
            "is_postventa": False, "is_test": True, "test_seed": seed,
            "created_by": "sistema", "created_by_name": "Sistema (prueba)", "created_by_role": "sistema",
            "created_at": now, "updated_at": now,
        })
        created += 1
    return created


@app.on_event("startup")
async def create_test_tech_orders_once():
    """Una sola vez: 10 servicios de PRUEBA en cola de instalación para los técnicos."""
    from pymongo.errors import DuplicateKeyError
    try:
        await db.migrations.insert_one({"_id": TEST_TECH_SEED, "started_at": datetime.now(timezone.utc).isoformat()})
    except DuplicateKeyError:
        return
    try:
        n = await _create_test_tech_orders()
        await db.migrations.update_one({"_id": TEST_TECH_SEED}, {"$set": {
            "finished_at": datetime.now(timezone.utc).isoformat(), "message": f"{n} servicio(s) de prueba para técnicos"}})
        logging.getLogger(__name__).info(f"[tecnicos] {n} servicio(s) de prueba en cola de instalación")
    except Exception as e:
        await db.migrations.delete_one({"_id": TEST_TECH_SEED})
        logging.getLogger(__name__).warning(f"No se pudieron crear los servicios de prueba para técnicos: {e}")


# 3 servicios de PRUEBA solo para el técnico Gustavo Florez
TEST_GUSTAVO_SEED = "test_tech_gustavo_2026_11_13"
TEST_GUSTAVO_ORDERS = [
    ("PRB301", "Mazda", "CX-5", "polarizado", {"service": "nanooptik", "description": "Polarizado - Nanooptik", "price": 650000}),
    ("PRB302", "Toyota", "Hilux", "ppf", {"service": "ppf_partes", "description": "PPF - Partes / Piezas", "price": 1500000,
                                         "ppf_scope": "partes", "ppf_finish": "brillante", "ppf_zones": ["exterior"],
                                         "ppf_parts": ["Manijas", "Espejos", "Farolas"],
                                         "ppf_parts_description": "Exterior: Manijas, Espejos, Farolas"}),
    ("PRB303", "Kia", "Sorento", "ultrasecure", {"service": "micras_300", "description": "Ultrasecure - 300 Micras", "price": 1200000,
                                                "film": "black_ceramic", "film_label": "Black Ceramic"}),
]


@app.on_event("startup")
async def create_test_gustavo_orders_once():
    """Una sola vez: 3 servicios de PRUEBA en cola de instalación para el técnico Gustavo Florez.
    Si el técnico todavía no existe, lo vuelve a intentar en el próximo arranque."""
    from pymongo.errors import DuplicateKeyError
    try:
        await db.migrations.insert_one({"_id": TEST_GUSTAVO_SEED, "started_at": datetime.now(timezone.utc).isoformat()})
    except DuplicateKeyError:
        return
    try:
        tech = await db.users.find_one({"role": UserRole.TECNICO.value, "is_active": {"$ne": False},
                                        "name": {"$regex": r"^\s*gustavo\s+fl[oó]rez", "$options": "i"}},
                                       {"_id": 0, "id": 1, "name": 1})
        if not tech:
            await db.migrations.delete_one({"_id": TEST_GUSTAVO_SEED})
            logging.getLogger(__name__).warning("[tecnicos] No existe el técnico Gustavo Florez: no se crearon sus servicios de prueba")
            return
        n = await _create_test_tech_orders(TEST_GUSTAVO_SEED, TEST_GUSTAVO_ORDERS, [tech], "PRUEBA Gustavo")
        await db.migrations.update_one({"_id": TEST_GUSTAVO_SEED}, {"$set": {
            "finished_at": datetime.now(timezone.utc).isoformat(), "message": f"{n} servicio(s) de prueba para {tech['name']}"}})
        logging.getLogger(__name__).info(f"[tecnicos] {n} servicio(s) de prueba para {tech['name']}")
    except Exception as e:
        await db.migrations.delete_one({"_id": TEST_GUSTAVO_SEED})
        logging.getLogger(__name__).warning(f"No se pudieron crear los servicios de prueba de Gustavo Florez: {e}")


# 2 servicios de PRUEBA para que Gustavo Florez envíe las medidas a corte
TEST_GUSTAVO_MED_SEED = "test_tech_gustavo_medidas_2026_11_13"
TEST_GUSTAVO_MED_ORDERS = [
    ("PRB304", "Chevrolet", "Captiva", "polarizado", {"service": "black_ceramic_autobahn", "description": "Polarizado - Black Ceramic Autobahn", "price": 900000}),
    ("PRB305", "Nissan", "X-Trail", "ultrasecure", {"service": "micras_300", "description": "Ultrasecure - 300 Micras", "price": 1200000,
                                                   "film": "nano", "film_label": "Nano"}),
]


@app.on_event("startup")
async def create_test_gustavo_measure_orders_once():
    """Una sola vez: 2 servicios de PRUEBA en corte esperando que Gustavo Florez envíe las medidas."""
    from pymongo.errors import DuplicateKeyError
    try:
        await db.migrations.insert_one({"_id": TEST_GUSTAVO_MED_SEED, "started_at": datetime.now(timezone.utc).isoformat()})
    except DuplicateKeyError:
        return
    try:
        tech = await db.users.find_one({"role": UserRole.TECNICO.value, "is_active": {"$ne": False},
                                        "name": {"$regex": r"^\s*gustavo\s+fl[oó]rez", "$options": "i"}},
                                       {"_id": 0, "id": 1, "name": 1})
        if not tech:
            await db.migrations.delete_one({"_id": TEST_GUSTAVO_MED_SEED})
            logging.getLogger(__name__).warning("[tecnicos] No existe el técnico Gustavo Florez: no se crearon sus servicios para medidas")
            return
        n = await _create_test_tech_orders(TEST_GUSTAVO_MED_SEED, TEST_GUSTAVO_MED_ORDERS, [tech], "PRUEBA Medidas Gustavo", stage="medidas")
        await db.migrations.update_one({"_id": TEST_GUSTAVO_MED_SEED}, {"$set": {
            "finished_at": datetime.now(timezone.utc).isoformat(), "message": f"{n} servicio(s) para medidas de {tech['name']}"}})
        logging.getLogger(__name__).info(f"[tecnicos] {n} servicio(s) para medidas de {tech['name']}")
    except Exception as e:
        await db.migrations.delete_one({"_id": TEST_GUSTAVO_MED_SEED})
        logging.getLogger(__name__).warning(f"No se pudieron crear los servicios para medidas de Gustavo Florez: {e}")


# 3 servicios de PRUEBA solo para el técnico Mauricio Almanza
TEST_MAURICIO_SEED = "test_tech_mauricio_2026_11_13"
TEST_MAURICIO_ENTRY_SHA256 = "082e9fb1b8f6f6d548f023205552cd71f1c0038fa457be54abdbd9aa9e57761a"
TEST_MAURICIO_ORDERS = [
    ("PRB401", "Renault", "Sandero", "polarizado", {"service": "huperoptik", "description": "Polarizado - Huperoptik", "price": 1000000}),
    ("PRB402", "Ford", "Ranger", "ppf", {"service": "ppf_partes", "description": "PPF - Partes / Piezas", "price": 1600000,
                                        "ppf_scope": "partes", "ppf_finish": "brillante", "ppf_zones": ["exterior"],
                                        "ppf_parts": ["Manijas", "Estribos", "Farolas"],
                                        "ppf_parts_description": "Exterior: Manijas, Estribos, Farolas"}),
    ("PRB403", "Hyundai", "Creta", "ultrasecure", {"service": "micras_300", "description": "Ultrasecure - 300 Micras", "price": 1200000,
                                                  "film": "huperoptik", "film_label": "HÜPER OPTIK"}),
]


@app.on_event("startup")
async def create_test_mauricio_orders_once():
    """Una sola vez: 3 servicios de PRUEBA en cola de instalación para el técnico Mauricio Almanza.
    Si el técnico todavía no existe, lo vuelve a intentar en el próximo arranque."""
    from pymongo.errors import DuplicateKeyError
    try:
        await db.migrations.insert_one({"_id": TEST_MAURICIO_SEED, "started_at": datetime.now(timezone.utc).isoformat()})
    except DuplicateKeyError:
        return
    try:
        # Se busca por su ID de entrada (guardado como huella SHA-256, no el número) y si no, por nombre
        import hashlib
        tech = None
        async for t in db.users.find({"role": UserRole.TECNICO.value, "is_active": {"$ne": False}, "entry_id": {"$ne": None}},
                                     {"_id": 0, "id": 1, "name": 1, "entry_id": 1}):
            if hashlib.sha256(str(t.get("entry_id") or "").encode()).hexdigest() == TEST_MAURICIO_ENTRY_SHA256:
                tech = t
                break
        if not tech:
            tech = await db.users.find_one({"role": UserRole.TECNICO.value, "is_active": {"$ne": False},
                                            "name": {"$regex": r"^(?=.*mauricio)(?=.*almanza)", "$options": "i"}},
                                           {"_id": 0, "id": 1, "name": 1})
        if not tech:
            await db.migrations.delete_one({"_id": TEST_MAURICIO_SEED})
            logging.getLogger(__name__).warning("[tecnicos] No existe el técnico Mauricio Almanza: no se crearon sus servicios de prueba")
            return
        n = await _create_test_tech_orders(TEST_MAURICIO_SEED, TEST_MAURICIO_ORDERS, [tech], "PRUEBA Mauricio")
        await db.migrations.update_one({"_id": TEST_MAURICIO_SEED}, {"$set": {
            "finished_at": datetime.now(timezone.utc).isoformat(), "message": f"{n} servicio(s) de prueba para {tech['name']}"}})
        logging.getLogger(__name__).info(f"[tecnicos] {n} servicio(s) de prueba para {tech['name']}")
    except Exception as e:
        await db.migrations.delete_one({"_id": TEST_MAURICIO_SEED})
        logging.getLogger(__name__).warning(f"No se pudieron crear los servicios de prueba de Mauricio Almanza: {e}")


# 3 servicios de PRUEBA solo para el técnico Miguel Arango
TEST_MIGUEL_SEED = "test_tech_miguel_2026_11_13"
TEST_MIGUEL_ORDERS = [
    ("PRB501", "Chevrolet", "Spark GT", "polarizado", {"service": "black_ceramic_autobahn", "description": "Polarizado - Black Ceramic Autobahn", "price": 900000}),
    ("PRB502", "Mazda", "BT-50", "ppf", {"service": "ppf_partes", "description": "PPF - Partes / Piezas", "price": 1500000,
                                        "ppf_scope": "partes", "ppf_finish": "brillante", "ppf_zones": ["exterior"],
                                        "ppf_parts": ["Manijas", "Espejos", "Stops"],
                                        "ppf_parts_description": "Exterior: Manijas, Espejos, Stops"}),
    ("PRB503", "Toyota", "Corolla", "ultrasecure", {"service": "micras_300", "description": "Ultrasecure - 300 Micras", "price": 1200000,
                                                   "film": "nano", "film_label": "Nano"}),
]


@app.on_event("startup")
async def create_test_miguel_orders_once():
    """Una sola vez: 3 servicios de PRUEBA en cola de instalación para el técnico Miguel Arango.
    Si el técnico todavía no existe, lo vuelve a intentar en el próximo arranque."""
    from pymongo.errors import DuplicateKeyError
    try:
        await db.migrations.insert_one({"_id": TEST_MIGUEL_SEED, "started_at": datetime.now(timezone.utc).isoformat()})
    except DuplicateKeyError:
        return
    try:
        tech = await db.users.find_one({"role": UserRole.TECNICO.value, "is_active": {"$ne": False},
                                        "name": {"$regex": r"^(?=.*miguel)(?=.*arango)", "$options": "i"}},
                                       {"_id": 0, "id": 1, "name": 1})
        if not tech:
            await db.migrations.delete_one({"_id": TEST_MIGUEL_SEED})
            logging.getLogger(__name__).warning("[tecnicos] No existe el técnico Miguel Arango: no se crearon sus servicios de prueba")
            return
        n = await _create_test_tech_orders(TEST_MIGUEL_SEED, TEST_MIGUEL_ORDERS, [tech], "PRUEBA Miguel")
        await db.migrations.update_one({"_id": TEST_MIGUEL_SEED}, {"$set": {
            "finished_at": datetime.now(timezone.utc).isoformat(), "message": f"{n} servicio(s) de prueba para {tech['name']}"}})
        logging.getLogger(__name__).info(f"[tecnicos] {n} servicio(s) de prueba para {tech['name']}")
    except Exception as e:
        await db.migrations.delete_one({"_id": TEST_MIGUEL_SEED})
        logging.getLogger(__name__).warning(f"No se pudieron crear los servicios de prueba de Miguel Arango: {e}")


# 3 servicios de PRUEBA en corte para que Miguel Arango coloque las medidas
TEST_MIGUEL_MED_SEED = "test_tech_miguel_medidas_2026_11_13"
TEST_MIGUEL_MED_ORDERS = [
    ("PRB504", "Kia", "Rio", "polarizado", {"service": "nanooptik", "description": "Polarizado - Nanooptik", "price": 650000}),
    ("PRB505", "Volkswagen", "Amarok", "polarizado", {"service": "huperoptik", "description": "Polarizado - Huperoptik", "price": 1000000}),
    ("PRB506", "Renault", "Arkana", "ultrasecure", {"service": "micras_300", "description": "Ultrasecure - 300 Micras", "price": 1200000,
                                                   "film": "black_ceramic", "film_label": "Black Ceramic"}),
]


@app.on_event("startup")
async def create_test_miguel_measure_orders_once():
    """Una sola vez: 3 servicios de PRUEBA en corte esperando que Miguel Arango coloque las medidas."""
    from pymongo.errors import DuplicateKeyError
    try:
        await db.migrations.insert_one({"_id": TEST_MIGUEL_MED_SEED, "started_at": datetime.now(timezone.utc).isoformat()})
    except DuplicateKeyError:
        return
    try:
        tech = await db.users.find_one({"role": UserRole.TECNICO.value, "is_active": {"$ne": False},
                                        "name": {"$regex": r"^(?=.*miguel)(?=.*arango)", "$options": "i"}},
                                       {"_id": 0, "id": 1, "name": 1})
        if not tech:
            await db.migrations.delete_one({"_id": TEST_MIGUEL_MED_SEED})
            logging.getLogger(__name__).warning("[tecnicos] No existe el técnico Miguel Arango: no se crearon sus servicios para medidas")
            return
        n = await _create_test_tech_orders(TEST_MIGUEL_MED_SEED, TEST_MIGUEL_MED_ORDERS, [tech], "PRUEBA Medidas Miguel", stage="medidas")
        await db.migrations.update_one({"_id": TEST_MIGUEL_MED_SEED}, {"$set": {
            "finished_at": datetime.now(timezone.utc).isoformat(), "message": f"{n} servicio(s) para medidas de {tech['name']}"}})
        logging.getLogger(__name__).info(f"[tecnicos] {n} servicio(s) para medidas de {tech['name']}")
    except Exception as e:
        await db.migrations.delete_one({"_id": TEST_MIGUEL_MED_SEED})
        logging.getLogger(__name__).warning(f"No se pudieron crear los servicios para medidas de Miguel Arango: {e}")


# 3 servicios de PRUEBA para el técnico Freddy Rivera: 2 para instalar y 1 para colocar medidas
TEST_FREDDY_SEED = "test_tech_freddy_2026_11_13"
TEST_FREDDY_INSTALL_ORDERS = [
    ("PRB601", "Mazda", "2", "polarizado", {"service": "nanooptik", "description": "Polarizado - Nanooptik", "price": 650000}),
    ("PRB602", "Toyota", "Fortuner SW4", "ultrasecure", {"service": "micras_300", "description": "Ultrasecure - 300 Micras", "price": 1200000,
                                                         "film": "black_ceramic", "film_label": "Black Ceramic"}),
]
TEST_FREDDY_MEASURE_ORDERS = [
    ("PRB603", "Kia", "Seltos", "polarizado", {"service": "huperoptik", "description": "Polarizado - Huperoptik", "price": 1000000}),
]


@app.on_event("startup")
async def create_test_freddy_orders_once():
    """Una sola vez: 3 servicios de PRUEBA para Freddy Rivera (2 en cola de instalación y 1 en corte esperando sus medidas).
    Si el técnico todavía no existe, lo vuelve a intentar en el próximo arranque."""
    from pymongo.errors import DuplicateKeyError
    try:
        await db.migrations.insert_one({"_id": TEST_FREDDY_SEED, "started_at": datetime.now(timezone.utc).isoformat()})
    except DuplicateKeyError:
        return
    try:
        tech = await db.users.find_one({"role": UserRole.TECNICO.value, "is_active": {"$ne": False},
                                        "name": {"$regex": r"^(?=.*fredd?y)(?=.*rivera)", "$options": "i"}},
                                       {"_id": 0, "id": 1, "name": 1})
        if not tech:
            await db.migrations.delete_one({"_id": TEST_FREDDY_SEED})
            logging.getLogger(__name__).warning("[tecnicos] No existe el técnico Freddy Rivera: no se crearon sus servicios de prueba")
            return
        n = await _create_test_tech_orders(TEST_FREDDY_SEED, TEST_FREDDY_INSTALL_ORDERS, [tech], "PRUEBA Freddy")
        n += await _create_test_tech_orders(TEST_FREDDY_SEED, TEST_FREDDY_MEASURE_ORDERS, [tech], "PRUEBA Medidas Freddy", stage="medidas")
        await db.migrations.update_one({"_id": TEST_FREDDY_SEED}, {"$set": {
            "finished_at": datetime.now(timezone.utc).isoformat(), "message": f"{n} servicio(s) de prueba para {tech['name']}"}})
        logging.getLogger(__name__).info(f"[tecnicos] {n} servicio(s) de prueba para {tech['name']} (1 para medidas)")
    except Exception as e:
        await db.migrations.delete_one({"_id": TEST_FREDDY_SEED})
        logging.getLogger(__name__).warning(f"No se pudieron crear los servicios de prueba de Freddy Rivera: {e}")


# 3 servicios de PRUEBA para el técnico Dainer: 2 para instalar y 1 para colocar medidas
TEST_DAINER_SEED = "test_tech_dainer_2026_11_17"
TEST_DAINER_INSTALL_ORDERS = [
    ("PRB701", "Chevrolet", "Tracker", "polarizado", {"service": "nanooptik", "description": "Polarizado - Nanooptik", "price": 650000}),
    ("PRB702", "Volkswagen", "T-Cross", "ppf", {"service": "ppf_full_body", "description": "PPF - Full Body", "price": 9000000,
                                                 "ppf_scope": "full", "ppf_finish": "brillante"}),
]
TEST_DAINER_MEASURE_ORDERS = [
    ("PRB703", "Renault", "Duster", "polarizado", {"service": "huperoptik", "description": "Polarizado - Huperoptik", "price": 1000000}),
]


@app.on_event("startup")
async def create_test_dainer_orders_once():
    """Una sola vez: 3 servicios de PRUEBA para Dainer (2 en cola de instalación y 1 en corte esperando sus medidas).
    Si el técnico todavía no existe, lo vuelve a intentar en el próximo arranque."""
    from pymongo.errors import DuplicateKeyError
    try:
        await db.migrations.insert_one({"_id": TEST_DAINER_SEED, "started_at": datetime.now(timezone.utc).isoformat()})
    except DuplicateKeyError:
        return
    try:
        tech = await db.users.find_one({"role": UserRole.TECNICO.value, "is_active": {"$ne": False},
                                        "name": {"$regex": r"\bda[iy]ner", "$options": "i"}},
                                       {"_id": 0, "id": 1, "name": 1})
        if not tech:
            await db.migrations.delete_one({"_id": TEST_DAINER_SEED})
            logging.getLogger(__name__).warning("[tecnicos] No existe el técnico Dainer: no se crearon sus servicios de prueba")
            return
        n = await _create_test_tech_orders(TEST_DAINER_SEED, TEST_DAINER_INSTALL_ORDERS, [tech], "PRUEBA Dainer")
        n += await _create_test_tech_orders(TEST_DAINER_SEED, TEST_DAINER_MEASURE_ORDERS, [tech], "PRUEBA Medidas Dainer", stage="medidas")
        await db.migrations.update_one({"_id": TEST_DAINER_SEED}, {"$set": {
            "finished_at": datetime.now(timezone.utc).isoformat(), "message": f"{n} servicio(s) de prueba para {tech['name']}"}})
        logging.getLogger(__name__).info(f"[tecnicos] {n} servicio(s) de prueba para {tech['name']} (1 para medidas)")
    except Exception as e:
        await db.migrations.delete_one({"_id": TEST_DAINER_SEED})
        logging.getLogger(__name__).warning(f"No se pudieron crear los servicios de prueba de Dainer: {e}")


# 3 servicios de PRUEBA de Ultrasecure para el técnico Jose Alfredo, en cola de instalación
TEST_JOSE_ALFREDO_SEED = "test_tech_jose_alfredo_2026_11_17"
TEST_JOSE_ALFREDO_ORDERS = [
    ("PRB801", "Toyota", "Land Cruiser", "ultrasecure", {"service": "micras_300", "description": "Ultrasecure - 300 Micras", "price": 1200000,
                                                         "film": "black_ceramic", "film_label": "Black Ceramic"}),
    ("PRB802", "Chevrolet", "Tahoe", "ultrasecure", {"service": "micras_300", "description": "Ultrasecure - 300 Micras", "price": 1200000,
                                                     "film": "nano", "film_label": "Nano"}),
    ("PRB803", "BMW", "X5", "ultrasecure", {"service": "micras_300", "description": "Ultrasecure - 300 Micras", "price": 1200000,
                                            "film": "huperoptik", "film_label": "HÜPER OPTIK"}),
]


@app.on_event("startup")
async def create_test_jose_alfredo_orders_once():
    """Una sola vez: 3 servicios de PRUEBA de Ultrasecure para Jose Alfredo, listos para instalar.
    Si el técnico todavía no existe, lo vuelve a intentar en el próximo arranque."""
    from pymongo.errors import DuplicateKeyError
    try:
        await db.migrations.insert_one({"_id": TEST_JOSE_ALFREDO_SEED, "started_at": datetime.now(timezone.utc).isoformat()})
    except DuplicateKeyError:
        return
    try:
        tech = await db.users.find_one({"role": UserRole.TECNICO.value, "is_active": {"$ne": False},
                                        "name": {"$regex": r"^(?=.*jos[eéÉ](?![a-zñ]))(?=.*alfredo)", "$options": "i"}},
                                       {"_id": 0, "id": 1, "name": 1})
        if not tech:
            await db.migrations.delete_one({"_id": TEST_JOSE_ALFREDO_SEED})
            logging.getLogger(__name__).warning("[tecnicos] No existe el técnico Jose Alfredo: no se crearon sus servicios de prueba")
            return
        n = await _create_test_tech_orders(TEST_JOSE_ALFREDO_SEED, TEST_JOSE_ALFREDO_ORDERS, [tech], "PRUEBA Ultrasecure")
        await db.migrations.update_one({"_id": TEST_JOSE_ALFREDO_SEED}, {"$set": {
            "finished_at": datetime.now(timezone.utc).isoformat(), "message": f"{n} servicio(s) de prueba para {tech['name']}"}})
        logging.getLogger(__name__).info(f"[tecnicos] {n} servicio(s) de prueba de Ultrasecure para {tech['name']}")
    except Exception as e:
        await db.migrations.delete_one({"_id": TEST_JOSE_ALFREDO_SEED})
        logging.getLogger(__name__).warning(f"No se pudieron crear los servicios de prueba de Jose Alfredo: {e}")


# 2 servicios de PRUEBA para que Jose Alfredo coloque medidas (en corte, esperando sus medidas)
TEST_JOSE_ALFREDO_MED_SEED = "test_tech_jose_alfredo_medidas_2026_11_17"
TEST_JOSE_ALFREDO_MEASURE_ORDERS = [
    ("PRB804", "Mitsubishi", "Montero Sport", "ultrasecure", {"service": "micras_300", "description": "Ultrasecure - 300 Micras", "price": 1200000,
                                                              "film": "black_ceramic", "film_label": "Black Ceramic"}),
    ("PRB805", "Volkswagen", "Tiguan", "polarizado", {"service": "nanooptik", "description": "Polarizado - Nanooptik", "price": 650000}),
]


@app.on_event("startup")
async def create_test_jose_alfredo_measure_orders_once():
    """Una sola vez: 2 servicios de PRUEBA en corte esperando que Jose Alfredo coloque las medidas.
    Si el técnico todavía no existe, lo vuelve a intentar en el próximo arranque."""
    from pymongo.errors import DuplicateKeyError
    try:
        await db.migrations.insert_one({"_id": TEST_JOSE_ALFREDO_MED_SEED, "started_at": datetime.now(timezone.utc).isoformat()})
    except DuplicateKeyError:
        return
    try:
        tech = await db.users.find_one({"role": UserRole.TECNICO.value, "is_active": {"$ne": False},
                                        "name": {"$regex": r"^(?=.*jos[eéÉ](?![a-zñ]))(?=.*alfredo)", "$options": "i"}},
                                       {"_id": 0, "id": 1, "name": 1})
        if not tech:
            await db.migrations.delete_one({"_id": TEST_JOSE_ALFREDO_MED_SEED})
            logging.getLogger(__name__).warning("[tecnicos] No existe el técnico Jose Alfredo: no se crearon sus servicios de medidas")
            return
        n = await _create_test_tech_orders(TEST_JOSE_ALFREDO_MED_SEED, TEST_JOSE_ALFREDO_MEASURE_ORDERS, [tech], "PRUEBA Medidas Jose Alfredo", stage="medidas")
        await db.migrations.update_one({"_id": TEST_JOSE_ALFREDO_MED_SEED}, {"$set": {
            "finished_at": datetime.now(timezone.utc).isoformat(), "message": f"{n} servicio(s) para medidas de {tech['name']}"}})
        logging.getLogger(__name__).info(f"[tecnicos] {n} servicio(s) para colocar medidas de {tech['name']}")
    except Exception as e:
        await db.migrations.delete_one({"_id": TEST_JOSE_ALFREDO_MED_SEED})
        logging.getLogger(__name__).warning(f"No se pudieron crear los servicios de medidas de Jose Alfredo: {e}")


# 3 servicios de PRUEBA de Detailing para el técnico Yonathan Romel (no pasan por Corte: quedan listos para hacer)
TEST_YONATHAN_SEED = "test_tech_yonathan_detailing_2026_11_17"
TEST_YONATHAN_ORDERS = [
    ("PRB901", "Mazda", "CX-30", "detailing", {"service": "ceramico_3_anos", "description": "Detailing - Cerámico 3 años", "price": 1500000}),
    ("PRB902", "Toyota", "Corolla Cross", "detailing", {"service": "polichado_profesional", "description": "Detailing - Polichado Profesional", "price": 450000}),
    ("PRB903", "Kia", "Sportage", "detailing", {"service": "mantenimiento_ceramico", "description": "Detailing - Mantenimiento Cerámico 3 y 5 años", "price": 500000}),
]


@app.on_event("startup")
async def create_test_yonathan_orders_once():
    """Una sola vez: 3 servicios de PRUEBA de Detailing asignados a Yonathan Romel.
    Si el técnico todavía no existe, lo vuelve a intentar en el próximo arranque."""
    from pymongo.errors import DuplicateKeyError
    try:
        await db.migrations.insert_one({"_id": TEST_YONATHAN_SEED, "started_at": datetime.now(timezone.utc).isoformat()})
    except DuplicateKeyError:
        return
    try:
        tech = await db.users.find_one({"role": UserRole.TECNICO.value, "is_active": {"$ne": False},
                                        "name": {"$regex": r"^(?=.*[yj]h?onath?an)(?=.*romm?el)", "$options": "i"}},
                                       {"_id": 0, "id": 1, "name": 1})
        if not tech:
            await db.migrations.delete_one({"_id": TEST_YONATHAN_SEED})
            logging.getLogger(__name__).warning("[tecnicos] No existe el técnico Yonathan Romel: no se crearon sus servicios de prueba")
            return
        n = await _create_test_tech_orders(TEST_YONATHAN_SEED, TEST_YONATHAN_ORDERS, [tech], "PRUEBA Detailing")
        # Detailing no lleva corte: quedan asignados sin estado de corte, como los servicios reales
        await db.orders.update_many({"test_seed": TEST_YONATHAN_SEED}, {"$unset": {"cutting_status": "", "cutting_completed_at": ""},
                                                                         "$set": {"service_time_minutes": 180}})
        await db.migrations.update_one({"_id": TEST_YONATHAN_SEED}, {"$set": {
            "finished_at": datetime.now(timezone.utc).isoformat(), "message": f"{n} servicio(s) de Detailing para {tech['name']}"}})
        logging.getLogger(__name__).info(f"[tecnicos] {n} servicio(s) de prueba de Detailing para {tech['name']}")
    except Exception as e:
        await db.migrations.delete_one({"_id": TEST_YONATHAN_SEED})
        logging.getLogger(__name__).warning(f"No se pudieron crear los servicios de prueba de Yonathan Romel: {e}")


# Pedido del administrador (30-nov-2026): 10 servicios de PRUEBA ya pagados para ver la Consolidación de servicios.
TEST_CONSOLIDATION_SEED = "test_consolidacion_servicios_2026_11_30"
# (placa, marca, modelo, [(servicio, descripción, precio)], [(método, valor, referencia, revisión)], requiere factura)
TEST_CONSOLIDATION_ORDERS = [
    ("PRC001", "Seat", "Ibiza", [("polarizado", "Polarizado Nanooptik", 1500000)], [("efectivo", 1500000, "31714", "confirmado")], False),
    ("PRC002", "Cupra", "Formentor", [("polarizado", "Polarizado Huperoptik", 950000)], [("tarjeta_credito", 950000, "31679", "pendiente")], True),
    ("PRC003", "BMW", "340i", [("ppf", "PPF Full Front", 500000)], [("tarjeta_credito", 500000, "31711", "pendiente")], True),
    ("PRC004", "Mazda", "CX-90", [("polarizado", "Polarizado Ultraoptik", 1800000), ("ppf", "PPF Capó", 1100000)],
     [("tarjeta_credito", 2900000, "31704", "confirmado")], True),
    ("PRC005", "BMW", "X3", [("polarizado", "Polarizado Black Ceramic", 300000)], [("bancolombia", 300000, "31684", "confirmado")], False),
    ("PRC006", "Kia", "Niro", [("polarizado", "Polarizado Nanooptik", 1500000)], [("tarjeta_credito", 1500000, "31709", "pendiente")], True),
    ("PRC007", "Toyota", "Corolla", [("polarizado", "Polarizado Huperoptik", 1700000)], [("bancolombia", 1700000, "31671", "pendiente")], False),
    ("PRC008", "Deepal", "S05", [("polarizado", "Polarizado Ultraoptik", 1600000)],
     [("bancolombia", 1000000, "31718", "confirmado"), ("efectivo", 600000, "31719", "pendiente")], False),
    ("PRC009", "Toyota", "Corolla Cross", [("ppf", "PPF Full Body", 2000000)], [("bancolombia", 2000000, "31702", "pendiente")], False),
    ("PRC010", "Renault", "Logan", [("polarizado", "Polarizado Black Ceramic", 520000)], [("nequi", 520000, "31705", "pendiente")], False),
]


async def _create_test_consolidation_orders() -> int:
    """10 servicios de PRUEBA entregados y pagados (Efectivo, Bancolombia, Tarjeta crédito, Nequi), unos ya confirmados
    por Gerencia y otros por confirmar. Se quitan con "Quitar pruebas" en Consolidación de servicios."""
    start = datetime.now(timezone.utc) - timedelta(hours=3)
    today = get_colombia_time().strftime("%Y-%m-%d")
    created = 0
    for i, (plate, brand, model, svcs, pays, invoice) in enumerate(TEST_CONSOLIDATION_ORDERS):
        if await db.orders.find_one({"plate": plate, "test_seed": TEST_CONSOLIDATION_SEED}, {"_id": 1}):
            continue
        when = (start + timedelta(minutes=17 * i)).isoformat()
        total = float(sum(price for _, _, price in svcs))
        tax_base = _round_peso(total / (1 + IVA_RATE)) if invoice else total
        code = generate_order_code()
        oid = str(uuid.uuid4())
        await db.orders.insert_one({
            "id": oid, "order_code": code, "qr_code": generate_qr_code(code),
            "client_name": f"PRUEBA Consolidación {i + 1}", "client_phone": "3000000000", "client_email": None, "client_cedula": None,
            "plate": plate, "brand": brand, "model": model, "year": None, "color": None, "vehicle_type": "auto",
            "date": today, "time_slot": "franja_1", "scheduled_time": f"{8 + i % 8:02d}:00", "is_priority": False,
            "services": [{"service": sid, "description": desc, "price": price, "parts": [], "extras": []} for sid, desc, price in svcs],
            "negotiated_value": total, "final_value": total, "requires_invoice": invoice, "retention_applied": True if invoice else None,
            "tax_base": tax_base, "iva_amount": round(total - tax_base, 2), "payment_method": pays[0][0],
            "amount_paid": total, "paid_at": when, "status": OrderStatus.ENTREGADO.value, "delivered_at": when,
            "notes": "SERVICIO DE PRUEBA para ver la Consolidación de servicios. Se quita con 'Quitar pruebas' en esa pantalla.",
            "ingreso_at": when, "checkin_by_name": "Prueba", "risk_agreement_accepted": True, "inspection_photos": [],
            "is_postventa": False, "is_test": True, "test_seed": TEST_CONSOLIDATION_SEED,
            "created_by": "sistema", "created_by_name": "Sistema (prueba)", "created_by_role": "sistema",
            "created_at": when, "updated_at": when,
        })
        for j, (method, amount, ref, review) in enumerate(pays):
            paid_at = (start + timedelta(minutes=17 * i + 5 * j)).isoformat()
            await db.payments.insert_one({
                "id": str(uuid.uuid4()), "order_id": oid, "order_code": code, "plate": plate,
                "client_name": f"PRUEBA Consolidación {i + 1}", "client_cedula": None, "amount": float(amount), "method": method,
                "reference": ref, "notes": "Pago de prueba", "created_at": paid_at, "created_by": "sistema",
                "created_by_name": "Sistema (prueba)", "has_receipt": False, "receipt_type": None, "receipt_name": None,
                "review_status": review, "is_test": True, "test_seed": TEST_CONSOLIDATION_SEED,
                **({"reviewed_at": paid_at, "reviewed_by_name": "Sistema (prueba)"} if review == "confirmado" else {}),
            })
        created += 1
    return created


@app.on_event("startup")
async def create_test_consolidation_orders_once():
    """Una sola vez: 10 servicios de PRUEBA pagados para la Consolidación de servicios (Gerencia)."""
    from pymongo.errors import DuplicateKeyError
    try:
        await db.migrations.insert_one({"_id": TEST_CONSOLIDATION_SEED, "started_at": datetime.now(timezone.utc).isoformat()})
    except DuplicateKeyError:
        return
    try:
        n = await _create_test_consolidation_orders()
        await db.migrations.update_one({"_id": TEST_CONSOLIDATION_SEED}, {"$set": {
            "finished_at": datetime.now(timezone.utc).isoformat(), "message": f"{n} servicio(s) de prueba pagados"}})
        logging.getLogger(__name__).info(f"[consolidacion] {n} servicio(s) de prueba pagados para la Consolidación de servicios")
    except Exception as e:
        await db.migrations.delete_one({"_id": TEST_CONSOLIDATION_SEED})
        logging.getLogger(__name__).warning(f"No se pudieron crear los servicios de prueba de la Consolidación: {e}")


@api_router.post("/management/test-data/load")
async def load_test_consolidation(current_user: dict = Depends(require_roles(RECEIPT_REVIEW_ROLES))):
    """Carga los 10 servicios de PRUEBA pagados hoy para capacitación (si ya están cargados, no los repite)."""
    n = await _create_test_consolidation_orders()
    if not n:
        return {"message": "Los datos de prueba ya están cargados: quítalos primero para cargarlos de nuevo con la fecha de hoy",
                "created": 0}
    return {"message": f"{n} servicio(s) de prueba cargados con pagos de hoy", "created": n}


@api_router.post("/management/test-data/remove")
async def remove_test_consolidation(current_user: dict = Depends(require_roles(RECEIPT_REVIEW_ROLES))):
    """Quita los servicios de PRUEBA de la Consolidación de servicios con sus pagos."""
    ids = [o["id"] async for o in db.orders.find({"test_seed": TEST_CONSOLIDATION_SEED}, {"_id": 0, "id": 1})]
    pays = await db.payments.delete_many({"test_seed": TEST_CONSOLIDATION_SEED})
    if ids:
        await db.orders.delete_many({"id": {"$in": ids}})
        await db.order_history.delete_many({"order_id": {"$in": ids}})
        await db.alerts.delete_many({"order_id": {"$in": ids}})
    return {"message": f"{len(ids)} servicio(s) y {pays.deleted_count} pago(s) de prueba quitados" if ids else "No hay servicios de prueba",
            "removed": len(ids)}


# Pedido del administrador (09-dic-2026): la cuenta de coordinador "María coordinadora" es de Mario Sánchez.
RENAME_MARIO_SEED = "rename_maria_coordinadora_mario_sanchez_2026_12_09"


@app.on_event("startup")
async def rename_maria_coordinadora_once():
    """Una sola vez: renombra la cuenta "María coordinadora" a "Mario Sánchez" y le pone el usuario msanchez
    (si nadie más lo usa). Solo si hay exactamente una cuenta con ese nombre."""
    from pymongo.errors import DuplicateKeyError
    try:
        await db.migrations.insert_one({"_id": RENAME_MARIO_SEED, "started_at": datetime.now(timezone.utc).isoformat()})
    except DuplicateKeyError:
        return
    log = logging.getLogger(__name__)
    try:
        found = [u async for u in db.users.find({}, {"_id": 0, "id": 1, "name": 1, "role": 1, "email": 1, "username": 1})
                 if _plain_name(u.get("name")) == "maria coordinadora"]
        if len(found) != 1:
            msg = f"{len(found)} cuenta(s) llamadas 'María coordinadora': no se cambió nada"
        else:
            u = found[0]
            update: Dict[str, Any] = {"name": "Mario Sánchez"}
            if not u.get("username") and not await _login_taken("msanchez", exclude_id=u["id"]):
                update["username"] = "msanchez"
            await db.users.update_one({"id": u["id"]}, {"$set": update})
            msg = "María coordinadora → Mario Sánchez" + (" · usuario msanchez" if update.get("username") else "")
        await db.migrations.update_one({"_id": RENAME_MARIO_SEED}, {"$set": {
            "finished_at": datetime.now(timezone.utc).isoformat(), "message": msg}})
        log.info(f"[usuarios] {msg}")
    except Exception as e:
        await db.migrations.delete_one({"_id": RENAME_MARIO_SEED})
        log.warning(f"No se pudo renombrar a María coordinadora: {e}")


# Pedido del administrador (18-nov-2026): borrar los técnicos de prueba Juan Técnico, Pedro Técnico y tecnico1…tecnico6.
# Mismas reglas que "Borrar" en Configuración: copia en deleted_users y no borra a quien tenga servicios reales activos.
DELETE_TEST_TECHS_SEED = "delete_test_technicians_2026_11_18"
DELETE_TEST_TECH_NAMES = {"juan tecnico", "pedro tecnico", *(f"tecnico{i}" for i in range(1, 7))}


def _plain_name(name: str) -> str:
    import unicodedata
    t = "".join(c for c in unicodedata.normalize("NFKD", name or "") if not unicodedata.combining(c))
    return " ".join(t.lower().split())


@app.on_event("startup")
async def delete_test_technicians_once():
    from pymongo.errors import DuplicateKeyError
    try:
        await db.migrations.insert_one({"_id": DELETE_TEST_TECHS_SEED, "started_at": datetime.now(timezone.utc).isoformat()})
    except DuplicateKeyError:
        return
    log = logging.getLogger(__name__)
    try:
        deleted, kept = [], []
        async for user in db.users.find({"role": UserRole.TECNICO.value}, {"_id": 0}):
            plain = _plain_name(user.get("name"))
            if plain not in DELETE_TEST_TECH_NAMES and plain.replace(" ", "") not in DELETE_TEST_TECH_NAMES:
                continue
            uid = user["id"]
            active = await db.orders.count_documents({
                "status": {"$in": ACTIVE_ORDER_STATUSES}, "is_test": {"$ne": True},
                "$or": [{"assigned_technicians.id": uid}, {"assigned_technician_id": uid}, {"assigned_technician_2_id": uid}]})
            if active:
                kept.append(f"{user['name']} ({active} servicio(s) activo(s))")
                continue
            now = datetime.now(timezone.utc).isoformat()
            snapshot = {k: v for k, v in user.items() if k not in ("password", "pin_hash")}
            await db.deleted_users.insert_one({**snapshot, "deleted_at": now, "deleted_by": "sistema",
                                               "deleted_by_name": "Pedido del administrador"})
            await db.users.delete_one({"id": uid})
            await db.alerts.delete_many({"recipient_id": uid, "read": False})
            deleted.append(user["name"])
        await db.migrations.update_one({"_id": DELETE_TEST_TECHS_SEED}, {"$set": {
            "finished_at": datetime.now(timezone.utc).isoformat(), "deleted": deleted, "kept": kept}})
        log.info(f"[usuarios] Técnicos de prueba borrados: {', '.join(deleted) or 'ninguno'}"
                 + (f" · no se borraron (servicios activos): {', '.join(kept)}" if kept else ""))
    except Exception as e:
        await db.migrations.delete_one({"_id": DELETE_TEST_TECHS_SEED})
        log.warning(f"No se pudieron borrar los técnicos de prueba: {e}")


# Segundo pedido del administrador (18-nov-2026): borrar esos técnicos junto con sus servicios activos.
# Los servicios se guardan completos en deleted_orders (se pueden recuperar). Si un servicio también lo tiene
# un técnico que se queda, no se borra: solo se le quita el técnico borrado.
DELETE_TEST_TECHS_ORDERS_SEED = "delete_test_technicians_with_orders_2026_11_18"


def _is_deleted_tech_name(name: str) -> bool:
    plain = _plain_name(name)
    return plain in DELETE_TEST_TECH_NAMES or plain.replace(" ", "") in DELETE_TEST_TECH_NAMES


@app.on_event("startup")
async def delete_test_technicians_with_orders_once():
    from pymongo.errors import DuplicateKeyError
    try:
        await db.migrations.insert_one({"_id": DELETE_TEST_TECHS_ORDERS_SEED, "started_at": datetime.now(timezone.utc).isoformat()})
    except DuplicateKeyError:
        return
    log = logging.getLogger(__name__)
    try:
        techs = [u async for u in db.users.find({"role": UserRole.TECNICO.value}, {"_id": 0}) if _is_deleted_tech_name(u.get("name"))]
        ids = {u["id"] for u in techs}
        now = datetime.now(timezone.utc).isoformat()
        removed_orders, unassigned = [], []
        if ids:
            query = {"status": {"$in": ACTIVE_ORDER_STATUSES},
                     "$or": [{"assigned_technicians.id": {"$in": list(ids)}}, {"assigned_technician_id": {"$in": list(ids)}},
                             {"assigned_technician_2_id": {"$in": list(ids)}}]}
            async for o in db.orders.find(query, {"_id": 0}):
                staying = [t for t in _order_techs(o) if t.get("id") not in ids]
                if not staying:
                    await db.deleted_orders.insert_one({**o, "deleted_at": now, "deleted_by_name": "Pedido del administrador",
                                                        "deleted_reason": "Técnico de prueba borrado con sus servicios"})
                    await db.orders.delete_one({"id": o["id"]})
                    await db.alerts.delete_many({"order_id": o["id"]})
                    await db.ppf_cut_requests.delete_many({"order_id": o["id"], "status": "pendiente"})
                    removed_orders.append(f"{o.get('plate')} ({o.get('status')}{', prueba' if o.get('is_test') else ''})")
                else:
                    first, second = staying[0], (staying[1] if len(staying) > 1 else None)
                    await db.orders.update_one({"id": o["id"]}, {"$set": {
                        "assigned_technicians": [t for t in (o.get("assigned_technicians") or []) if t.get("id") not in ids] or
                                                [{"id": t["id"], "name": t.get("name"), "services": []} for t in staying],
                        "assigned_technician_id": first["id"], "assigned_technician_name": first.get("name"),
                        "assigned_technician_2_id": second["id"] if second else None,
                        "assigned_technician_2_name": second.get("name") if second else None,
                        "updated_at": now}})
                    unassigned.append(o.get("plate"))
        deleted = []
        for user in techs:
            snapshot = {k: v for k, v in user.items() if k not in ("password", "pin_hash")}
            await db.deleted_users.insert_one({**snapshot, "deleted_at": now, "deleted_by": "sistema",
                                               "deleted_by_name": "Pedido del administrador"})
            await db.users.delete_one({"id": user["id"]})
            await db.alerts.delete_many({"recipient_id": user["id"], "read": False})
            deleted.append(user["name"])
        await db.migrations.update_one({"_id": DELETE_TEST_TECHS_ORDERS_SEED}, {"$set": {
            "finished_at": datetime.now(timezone.utc).isoformat(), "deleted_users": deleted,
            "deleted_orders": removed_orders, "unassigned_orders": unassigned}})
        log.info(f"[usuarios] Borrados: {', '.join(deleted) or 'ninguno'} · servicios borrados ({len(removed_orders)}): "
                 f"{', '.join(removed_orders) or 'ninguno'}" + (f" · se les quitó el técnico: {', '.join(unassigned)}" if unassigned else ""))
    except Exception as e:
        await db.migrations.delete_one({"_id": DELETE_TEST_TECHS_ORDERS_SEED})
        log.warning(f"No se pudieron borrar los técnicos con sus servicios: {e}")


@api_router.post("/cutting/test-orders/remove")
async def remove_test_cutting_orders(current_user: dict = Depends(require_roles([UserRole.ADMIN]))):
    """Quita los servicios de PRUEBA de corte (y su historial y alertas). No devuelve metros a los rollos."""
    ids = [o["id"] async for o in db.orders.find({"test_seed": {"$in": [*TEST_CUTTING_SEEDS, TEST_TECH_SEED, TEST_GUSTAVO_SEED, TEST_GUSTAVO_MED_SEED, TEST_MAURICIO_SEED, TEST_MIGUEL_SEED, TEST_MIGUEL_MED_SEED, TEST_FREDDY_SEED, TEST_DAINER_SEED, TEST_JOSE_ALFREDO_SEED, TEST_JOSE_ALFREDO_MED_SEED, TEST_YONATHAN_SEED]}}, {"_id": 0, "id": 1})]
    if not ids:
        return {"message": "No hay servicios de prueba", "removed": 0}
    await db.orders.delete_many({"id": {"$in": ids}})
    await db.order_history.delete_many({"order_id": {"$in": ids}})
    await db.alerts.delete_many({"order_id": {"$in": ids}})
    return {"message": f"{len(ids)} servicio(s) de prueba quitados", "removed": len(ids)}


@app.on_event("shutdown")
async def shutdown_db_client():
    client.close()

from enum import Enum
from dataclasses import dataclass, field
from datetime import datetime, date
from typing import Optional, List, Dict, Any
import uuid


class LotStatus(Enum):
    QUEUED = "queued"
    ACTIVE = "active"
    CAUGHT = "caught"
    EXPIRED = "expired"
    STOPPED = "stopped"
    ERROR = "error"


class PaymentStatus(Enum):
    NOT_PAID = "not_paid"
    PAID = "paid"


@dataclass
class ClientData:
    first_name: str
    last_name: str
    nie: Optional[str] = None
    birth_year: Optional[int] = None
    tie_expiry: Optional[date] = None
    document_number: Optional[str] = None

    def to_dict(self) -> Dict:

        data = {
            'first_name': self.first_name,
            'last_name': self.last_name,
            'nie': self.nie,
            'birth_year': self.birth_year,
            'document_number': self.document_number
        }
        if self.tie_expiry:
            data['tie_expiry'] = self.tie_expiry.isoformat()
        return data

    @classmethod
    def from_dict(cls, data: Dict) -> 'ClientData':

        tie_expiry = None
        if data.get('tie_expiry'):
            tie_expiry = datetime.fromisoformat(data['tie_expiry']).date()

        return cls(
            first_name=data['first_name'],
            last_name=data['last_name'],
            nie=data.get('nie'),
            birth_year=data.get('birth_year'),
            tie_expiry=tie_expiry,
            document_number=data.get('document_number')
        )


@dataclass
class LotConfig:
    procedure: str
    province: str
    offices: List[str]
    date_range_start: date
    date_range_end: date
    phone: str
    email: str

    def to_dict(self) -> Dict:

        return {
            'procedure': self.procedure,
            'province': self.province,
            'offices': self.offices,
            'date_range_start': self.date_range_start.isoformat(),
            'date_range_end': self.date_range_end.isoformat(),
            'phone': self.phone,
            'email': self.email
        }

    @classmethod
    def from_dict(cls, data: Dict) -> 'LotConfig':
        """Create from dictionary"""
        return cls(
            procedure=data['procedure'],
            province=data['province'],
            offices=data.get('offices', []),
            date_range_start=datetime.fromisoformat(data['date_range_start']).date(),
            date_range_end=datetime.fromisoformat(data['date_range_end']).date(),
            phone=data['phone'],
            email=data['email']
        )


@dataclass
class Lot:
    client_data: ClientData
    config: LotConfig
    id: str = field(default_factory=lambda: str(uuid.uuid4()))
    status: LotStatus = LotStatus.QUEUED
    created_at: datetime = field(default_factory=datetime.now)
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    cita_date: Optional[datetime] = None
    cita_code: Optional[str] = None
    payment_status: PaymentStatus = PaymentStatus.NOT_PAID
    error_message: Optional[str] = None
    proxy_id: Optional[str] = None
    attempts: int = 0

    def is_expired(self) -> bool:

        return self.config.date_range_end < datetime.now().date()

    def get_age_hours(self) -> float:

        if self.started_at:
            return (datetime.now() - self.started_at).total_seconds() / 3600
        return (datetime.now() - self.created_at).total_seconds() / 3600


@dataclass
class CitaResult:
    date: datetime
    time: str
    office: str
    verification_code: str
    lot_id: str

    def to_dict(self) -> Dict:

        return {
            'date': self.date.isoformat(),
            'time': self.time,
            'office': self.office,
            'verification_code': self.verification_code,
            'lot_id': self.lot_id
        }


@dataclass
class HuntAttempt:
    lot_id: str
    attempt_time: datetime
    result: str
    details: Optional[str] = None
    proxy_id: Optional[str] = None
    error_message: Optional[str] = None

    def to_dict(self) -> Dict:

        return {
            'lot_id': self.lot_id,
            'attempt_time': self.attempt_time.isoformat(),
            'result': self.result,
            'details': self.details,
            'proxy_id': self.proxy_id,
            'error_message': self.error_message
        }


@dataclass
class ProxyInfo:
    id: str
    host: str
    port: int
    user: Optional[str] = None
    password: Optional[str] = None
    country: str = 'ES'
    last_used: Optional[datetime] = None
    banned_until: Optional[datetime] = None
    success_rate: float = 0.0
    total_attempts: int = 0

    def is_available(self) -> bool:

        if self.banned_until and self.banned_until > datetime.now():
            return False
        return True

    def get_url(self) -> str:

        if self.user and self.password:
            return f"http://{self.user}:{self.password}@{self.host}:{self.port}"
        return f"http://{self.host}:{self.port}"


@dataclass
class SystemStats:
    active_lots: int = 0
    queued_lots: int = 0
    caught_today: int = 0
    errors_today: int = 0
    success_rate: float = 0.0
    avg_hunt_time_minutes: float = 0.0
    available_proxies: int = 0
    available_phones: int = 0

    def to_dict(self) -> Dict:

        return {
            'active_lots': self.active_lots,
            'queued_lots': self.queued_lots,
            'caught_today': self.caught_today,
            'errors_today': self.errors_today,
            'success_rate': self.success_rate,
            'avg_hunt_time_minutes': self.avg_hunt_time_minutes,
            'available_proxies': self.available_proxies,
            'available_phones': self.available_phones
        }
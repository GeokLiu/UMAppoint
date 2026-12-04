from datetime import date
from typing import List

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.database import get_db
from app.gemini import generate_gemini_answer
from app.models import (
    AppRole,
    Appointment,
    AppointmentStatus,
    AvailabilitySlot,
    Lecturer,
    Profile,
    UserRole,
)
from app.security import get_current_user

router = APIRouter()

ACTIVE = (
    AppointmentStatus.pending,
    AppointmentStatus.approved,
    AppointmentStatus.cancellation_requested,
    AppointmentStatus.rescheduling_requested,
)


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=1000)


class ChatReply(BaseModel):
    answer: str
    suggestions: List[str] = Field(default_factory=list)


def _get_role(db: Session, user_id) -> str | None:
    row = db.query(UserRole.role).filter(UserRole.user_id == user_id).first()
    if not row:
        return None
    value = row[0]
    return value.value if hasattr(value, "value") else str(value)


def _build_context(db: Session, user: Profile, role: str | None) -> dict:
    """Build a minimal, authenticated context; never include other students' records."""
    context = {"today": date.today().isoformat(), "appointments": [], "pending_cancellations": [], "available_slots": []}

    own_appointments = (
        db.query(Appointment)
        .filter((Appointment.student_id == user.id) | (Appointment.lecturer_id == user.id))
        .order_by(Appointment.appointment_date.desc(), Appointment.start_time.desc())
        .limit(20)
        .all()
    )
    for item in own_appointments:
        status = item.status.value if hasattr(item.status, "value") else str(item.status)
        context["appointments"].append({
            "reference": item.ref_code or str(item.id)[:8],
            "date": item.appointment_date.isoformat(),
            "start": item.start_time.strftime("%H:%M"),
            "end": item.end_time.strftime("%H:%M"),
            "status": status,
            "purpose": getattr(item, "purpose", None),
            "location": getattr(item, "location", None),
        })

    cancellation_query = db.query(Appointment).filter(
        Appointment.status == AppointmentStatus.cancellation_requested
    )
    if role == AppRole.lecturer.value:
        cancellation_query = cancellation_query.filter(Appointment.lecturer_id == user.id)
    else:
        cancellation_query = cancellation_query.filter(Appointment.student_id == user.id)

    for item in cancellation_query.order_by(Appointment.updated_at.desc()).limit(10).all():
        requester = "you"
        if role == AppRole.lecturer.value and item.student and item.student.profile:
            requester = item.student.profile.full_name
        context["pending_cancellations"].append({
            "reference": item.ref_code or str(item.id)[:8],
            "date": item.appointment_date.isoformat(),
            "requested_by": requester,
        })

    slots = (
        db.query(AvailabilitySlot, Lecturer, Profile)
        .join(Lecturer, Lecturer.id == AvailabilitySlot.lecturer_id)
        .join(Profile, Profile.id == Lecturer.id)
        .filter(AvailabilitySlot.slot_date >= date.today())
        .order_by(AvailabilitySlot.slot_date, AvailabilitySlot.start_time)
        .limit(40)
        .all()
    )
    for slot, lecturer, lecturer_profile in slots:
        occupied = db.query(Appointment.id).filter(
            Appointment.slot_id == slot.id,
            Appointment.status.in_(ACTIVE),
        ).first()
        if not occupied:
            context["available_slots"].append({
                "lecturer": lecturer_profile.full_name,
                "date": slot.slot_date.isoformat(),
                "start": slot.start_time.strftime("%H:%M"),
                "end": slot.end_time.strftime("%H:%M"),
                "location": slot.location,
            })
        if len(context["available_slots"]) >= 10:
            break

    return context


@router.post("/message", response_model=ChatReply)
def chat_message(
    req: ChatRequest,
    db: Session = Depends(get_db),
    current_user: Profile = Depends(get_current_user),
):
    """Gemini-powered assistant grounded in the authenticated user's UMAppoint data."""
    role = _get_role(db, current_user.id)
    context = _build_context(db, current_user, role)
    answer = generate_gemini_answer(req.message, role or "unknown", context)
    return ChatReply(answer=answer, suggestions=[])

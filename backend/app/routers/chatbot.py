import re
from datetime import date
from typing import List

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.database import get_db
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


def _normalise(message: str) -> str:
    """Normalise punctuation and spacing before matching a help intent."""
    return re.sub(r"[^a-z0-9\s']", " ", message.lower()).strip()


def _get_role(db: Session, user_id) -> str | None:
    role = (
        db.query(UserRole.role)
        .filter(UserRole.user_id == user_id)
        .first()
    )
    if not role:
        return None
    value = role[0]
    return value.value if hasattr(value, "value") else str(value)


def _cancellation_requests(db: Session, current_user: Profile, role: str | None):
    query = db.query(Appointment).filter(
        Appointment.status == AppointmentStatus.cancellation_requested
    )
    if role == AppRole.lecturer.value:
        query = query.filter(Appointment.lecturer_id == current_user.id)
    elif role == AppRole.student.value:
        query = query.filter(Appointment.student_id == current_user.id)
    else:
        query = query.filter(
            (Appointment.student_id == current_user.id)
            | (Appointment.lecturer_id == current_user.id)
        )
    return query.order_by(
        Appointment.updated_at.desc(),
        Appointment.appointment_date.desc(),
    ).limit(5).all()


@router.post("/message", response_model=ChatReply)
def chat_message(
    req: ChatRequest,
    db: Session = Depends(get_db),
    current_user: Profile = Depends(get_current_user),
):
    """Authenticated rule-based assistant grounded in UMAppoint records.

    Answers product questions and retrieves only records belonging to the
    authenticated student or lecturer. It does not claim to be an LLM.
    """
    question = _normalise(req.message)
    role = _get_role(db, current_user.id)

    # Handle "who cancelled/requested cancellation?" before generic cancel FAQs.
    asks_who_cancelled = (
        "who" in question
        and "approve" not in question
        and any(word in question for word in ("cancel", "cancellation"))
    ) or any(
        phrase in question
        for phrase in (
            "who made the cancellation request",
            "who sent the cancellation request",
            "who requested cancellation",
            "who requested the cancellation",
            "who cancel request",
        )
    )
    if asks_who_cancelled:
        records = _cancellation_requests(db, current_user, role)
        if records and role == AppRole.lecturer.value:
            lines = []
            for item in records:
                student_name = (
                    item.student.profile.full_name
                    if item.student and item.student.profile
                    else "A student"
                )
                lines.append(
                    f"{student_name} requested cancellation for "
                    f"{item.ref_code or str(item.id)[:8]} "
                    f"({item.appointment_date.isoformat()})."
                )
            return ChatReply(
                answer=(
                    "These cancellation requests were submitted by students:\n"
                    + "\n".join(lines)
                    + "\nOpen Booking Requests to review each request and approve or decline it."
                ),
                suggestions=["How do I approve a cancellation?", "Show my appointments"],
            )
        if records and role == AppRole.student.value:
            lines = [
                f"{item.ref_code or str(item.id)[:8]} on {item.appointment_date.isoformat()}"
                for item in records
            ]
            return ChatReply(
                answer=(
                    "You submitted these cancellation requests:\n"
                    + "\n".join(lines)
                    + "\nThe lecturer must review each request. The appointment is not cancelled until the lecturer approves it."
                ),
                suggestions=["What happens if the lecturer declines?", "Show my appointments"],
            )
        return ChatReply(
            answer=(
                "In UMAppoint, the student submits a cancellation request from My Appointments "
                "and provides a reason. The lecturer receives the request and can approve or decline it. "
                "If approved, the appointment is cancelled; if declined, the original appointment remains. "
                "I couldn't find a pending cancellation request linked to your account."
            ),
            suggestions=["How do I request cancellation?", "Show my appointments"],
        )

    if any(phrase in question for phrase in (
        "how do i request cancellation",
        "how can i request cancellation",
        "how do i cancel",
        "cancel my appointment",
        "request cancellation",
        "cancellation request",
    )):
        return ChatReply(
            answer=(
                "To request cancellation as a student:\n"
                "1. Open My Appointments.\n"
                "2. Select the pending or approved appointment.\n"
                "3. Choose Request Cancellation.\n"
                "4. Enter a reason and submit.\n"
                "The lecturer will receive the request and decide whether to approve or decline it. "
                "Your appointment is not cancelled just because you submitted the request."
            ),
            suggestions=["Who can approve a cancellation?", "What happens if cancellation is declined?"],
        )

    if "approve" in question and any(word in question for word in ("cancel", "cancellation")):
        return ChatReply(
            answer=(
                "The lecturer assigned to the appointment reviews the student's cancellation request. "
                "The lecturer can approve it to cancel the appointment or decline it to keep the original appointment."
            ),
            suggestions=["How does a student request cancellation?", "Who requested cancellation?"],
        )

    if any(phrase in question for phrase in (
        "what happens if the lecturer declines",
        "if lecturer declines cancellation",
        "cancellation is declined",
        "decline cancellation",
    )):
        return ChatReply(
            answer=(
                "If the lecturer declines the cancellation request, the original appointment remains in place. "
                "The student should attend the originally approved consultation unless they agree on another arrangement."
            ),
            suggestions=["How do I request rescheduling?", "Show my appointments"],
        )

    if any(term in question for term in (
        "my appointment", "my booking", "upcoming appointment", "booking status",
        "show my appointments", "list my appointments",
    )):
        records = (
            db.query(Appointment)
            .filter(
                (Appointment.student_id == current_user.id)
                | (Appointment.lecturer_id == current_user.id)
            )
            .order_by(Appointment.appointment_date.desc(), Appointment.start_time.desc())
            .limit(10)
            .all()
        )
        if not records:
            return ChatReply(
                answer="There are no appointments linked to your account yet.",
                suggestions=["Show available slots", "How do I book an appointment?"],
            )
        lines = []
        for item in records[:5]:
            status_text = item.status.value if hasattr(item.status, "value") else str(item.status)
            lines.append(
                f"{item.ref_code or str(item.id)[:8]} — {item.appointment_date.isoformat()}, "
                f"{item.start_time.strftime('%H:%M')}-{item.end_time.strftime('%H:%M')}: "
                f"{status_text.replace('_', ' ').title()}"
            )
        return ChatReply(
            answer="Here are your latest appointments:\n" + "\n".join(lines),
            suggestions=["What does pending mean?", "Show available slots"],
        )

    if any(term in question for term in ("available", "availability", "free slot", "open slot")):
        rows = (
            db.query(AvailabilitySlot, Lecturer, Profile)
            .join(Lecturer, Lecturer.id == AvailabilitySlot.lecturer_id)
            .join(Profile, Profile.id == Lecturer.id)
            .filter(AvailabilitySlot.slot_date >= date.today())
            .order_by(AvailabilitySlot.slot_date, AvailabilitySlot.start_time)
            .limit(30)
            .all()
        )
        results = []
        for slot, lecturer, profile in rows:
            booked = db.query(Appointment.id).filter(
                Appointment.slot_id == slot.id,
                Appointment.status.in_(ACTIVE),
            ).first()
            if not booked:
                results.append(
                    f"{lecturer.title} {profile.full_name}: "
                    f"{slot.slot_date.isoformat()} {slot.start_time.strftime('%H:%M')}-"
                    f"{slot.end_time.strftime('%H:%M')} ({slot.location})"
                )
            if len(results) == 5:
                break
        if not results:
            return ChatReply(
                answer="There are no open future consultation slots available in the current schedule.",
                suggestions=["How do I book an appointment?", "Find a lecturer"],
            )
        return ChatReply(
            answer="These are up to five open future consultation slots from the database:\n"
            + "\n".join(results),
            suggestions=["How do I book an appointment?", "What does pending mean?"],
        )

    if "pending" in question:
        return ChatReply(
            answer=(
                "Pending means the student has submitted a booking request and the lecturer has not decided yet. "
                "The appointment is not confirmed until the lecturer approves it."
            ),
            suggestions=["What does approved mean?", "How do I check my appointment status?"],
        )

    if "approved" in question:
        return ChatReply(
            answer="Approved means the lecturer has accepted the booking. The consultation is confirmed for the date, time and location shown in My Appointments.",
            suggestions=["How do I reschedule?", "How do I request cancellation?"],
        )

    if "rejected" in question:
        return ChatReply(
            answer="Rejected means the lecturer declined the booking request. Check the appointment details for any lecturer note, then choose another available slot if you still need a consultation.",
            suggestions=["Show available slots", "How do I book an appointment?"],
        )

    if "completed" in question:
        return ChatReply(
            answer="Completed means the consultation has taken place and the appointment has been marked as completed by the lecturer.",
            suggestions=["Show my appointments", "Show available slots"],
        )

    if any(term in question for term in ("reschedule", "change time", "change appointment")):
        return ChatReply(
            answer=(
                "To request a different time, open My Appointments and select an approved appointment. "
                "Choose Reschedule, select another available slot with the same lecturer, enter your reason and submit. "
                "The lecturer must approve the request. Until approval, the original appointment remains in place."
            ),
            suggestions=["Show available slots", "What happens if rescheduling is declined?"],
        )

    if any(term in question for term in ("lecturer", "find", "search")):
        return ChatReply(
            answer="Open Find Lecturers to search by lecturer name or department. Open a lecturer's profile to view their details and available consultation slots.",
            suggestions=["Show available slots", "How do I book an appointment?"],
        )

    if any(term in question for term in ("book", "booking", "appointment", "consultation")):
        return ChatReply(
            answer=(
                "To book a consultation, sign in as a student, open Find Lecturers, choose a lecturer "
                "with an open slot, select the slot, enter a consultation purpose of at least five characters, "
                "and submit. Your request will appear as Pending until the lecturer responds."
            ),
            suggestions=["Show available slots", "What does pending mean?", "How do I request cancellation?"],
        )

    return ChatReply(
        answer=(
            "I couldn't identify the exact UMAppoint topic in your question. I can help with your appointments, "
            "booking, lecturer availability, cancellation requests, rescheduling and appointment statuses. "
            "Try asking a specific question, such as 'Who requested my cancellation?' or 'How do I reschedule?'"
        ),
        suggestions=[
            "Who requested cancellation?",
            "How do I request cancellation?",
            "Show my appointments",
            "Show available slots",
        ],
    )

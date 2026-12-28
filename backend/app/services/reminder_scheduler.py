from datetime import datetime, timedelta, timezone

from apscheduler.schedulers.background import BackgroundScheduler

from app.core.database import SessionLocal
from app.core.crypto import decrypt_secret
from app.models.models import Appointment, AppointmentStatus, Doctor, Clinic, Patient, User
from app.services.email_service import send_email

ACTIVE_STATUSES = (AppointmentStatus.scheduled, AppointmentStatus.confirmed)


def _send_reminder_batch(db, window_start, window_end, flag_field: str, label: str):
    appointments = (
        db.query(Appointment)
        .filter(
            Appointment.status.in_(ACTIVE_STATUSES),
            Appointment.scheduled_at >= window_start,
            Appointment.scheduled_at <= window_end,
            getattr(Appointment, flag_field).is_(False),
        )
        .all()
    )
    print(f"[reminder_scheduler] {label}: fenetre {window_start} - {window_end}, {len(appointments)} rdv trouve(s)", flush=True)

    for appt in appointments:
        doctor = db.get(Doctor, appt.doctor_id)
        if not doctor or not doctor.clinic_id:
            print(f"[reminder_scheduler] appointment {appt.id}: pas de medecin/clinique rattache", flush=True)
            continue
        clinic = db.get(Clinic, doctor.clinic_id)
        if not clinic or not clinic.reminder_email or not clinic.reminder_email_password_encrypted:
            print(f"[reminder_scheduler] appointment {appt.id}: clinique sans email configure", flush=True)
            continue

        patient = db.get(Patient, appt.patient_id)
        if not patient:
            print(f"[reminder_scheduler] appointment {appt.id}: patient introuvable", flush=True)
            continue
        patient_user = db.get(User, patient.user_id)
        if not patient_user or not patient_user.email:
            print(f"[reminder_scheduler] appointment {appt.id}: email patient manquant", flush=True)
            continue

        try:
            app_password = decrypt_secret(clinic.reminder_email_password_encrypted)
            subject = f"Rappel de rendez-vous - {label}"
            body = (
                f"Bonjour {patient.first_name},\n\n"
                f"Ceci est un rappel pour votre rendez-vous avec Dr. {doctor.last_name} "
                f"le {appt.scheduled_at.strftime('%d/%m/%Y a %H:%M')}.\n\n"
                f"Cordialement,\n{clinic.name}"
            )
            send_email(
                to_email=patient_user.email,
                subject=subject,
                body=body,
                sender_email=clinic.reminder_email,
                sender_app_password=app_password,
            )
            setattr(appt, flag_field, True)
            db.commit()
            print(f"[reminder_scheduler] appointment {appt.id}: email envoye avec succes a {patient_user.email}", flush=True)
        except Exception as e:
            print(f"[reminder_scheduler] echec envoi pour appointment {appt.id}: {e}", flush=True)
            db.rollback()


def run_reminder_check():
    db = SessionLocal()
    try:
        now = datetime.now(timezone.utc)
        print(f"[reminder_scheduler] tick a {now}", flush=True)

        _send_reminder_batch(
            db,
            window_start=now + timedelta(hours=23, minutes=45),
            window_end=now + timedelta(hours=24, minutes=15),
            flag_field="reminder_24h_sent",
            label="demain",
        )

        _send_reminder_batch(
            db,
            window_start=now + timedelta(minutes=45),
            window_end=now + timedelta(hours=1, minutes=15),
            flag_field="reminder_1h_sent",
            label="dans 1 heure",
        )
    except Exception as e:
        print(f"[reminder_scheduler] ERREUR GLOBALE dans run_reminder_check: {e}", flush=True)
    finally:
        db.close()


def start_scheduler():
    scheduler = BackgroundScheduler(timezone="UTC")
    scheduler.add_job(run_reminder_check, "interval", minutes=5, id="appointment_reminders")
    scheduler.start()
    print("[reminder_scheduler] scheduler demarre", flush=True)
    return scheduler
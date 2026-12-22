-- Ensure student withdrawal requests always create a non-null notification message.
-- A missing or blank profiles.full_name previously made the concatenated message NULL.

CREATE OR REPLACE FUNCTION public.request_cancellation(
  _appt uuid,
  _reason text DEFAULT NULL::text
)
RETURNS text
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path TO 'public'
AS $function$
DECLARE
  a record;
  sname text;
  student_display_name text;
BEGIN
  SELECT *
  INTO a
  FROM public.appointments
  WHERE id = _appt
  FOR UPDATE;

  IF NOT FOUND OR a.student_id <> auth.uid() THEN
    RAISE EXCEPTION 'Appointment not found.';
  END IF;

  SELECT full_name
  INTO sname
  FROM public.profiles
  WHERE id = auth.uid();

  student_display_name := COALESCE(NULLIF(BTRIM(sname), ''), 'A student');

  IF a.status = 'pending' THEN
    UPDATE public.appointments
    SET
      status = 'cancelled',
      student_request_reason = NULLIF(BTRIM(COALESCE(_reason, '')), '')
    WHERE id = _appt;

    PERFORM public.notify(
      a.lecturer_id,
      'Request withdrawn',
      student_display_name || ' withdrew their request for ' ||
        TO_CHAR(a.appointment_date, 'DD Mon YYYY') || '.',
      _appt
    );

    RETURN 'cancelled';
  ELSIF a.status = 'approved' THEN
    UPDATE public.appointments
    SET
      status = 'cancellation_requested',
      student_request_reason = NULLIF(BTRIM(COALESCE(_reason, '')), '')
    WHERE id = _appt;

    PERFORM public.notify(
      a.lecturer_id,
      'Cancellation requested',
      student_display_name || ' requested to cancel the consultation on ' ||
        TO_CHAR(a.appointment_date, 'DD Mon YYYY') || '.',
      _appt
    );

    RETURN 'cancellation_requested';
  ELSE
    RAISE EXCEPTION 'This appointment cannot be cancelled in its current status.';
  END IF;
END;
$function$;

-- Defensive safeguard: callers of notify() must never insert a NULL message.
CREATE OR REPLACE FUNCTION public.notify(
  _user uuid,
  _title text,
  _msg text,
  _appt uuid
)
RETURNS void
LANGUAGE sql
SECURITY DEFINER
SET search_path TO 'public'
AS $function$
  INSERT INTO public.notifications(user_id, title, message, appointment_id)
  VALUES (
    _user,
    COALESCE(NULLIF(BTRIM(_title), ''), 'Appointment update'),
    COALESCE(NULLIF(BTRIM(_msg), ''), 'You have a new appointment notification.'),
    _appt
  );
$function$;

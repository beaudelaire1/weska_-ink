from django.db import migrations


SQLITE_CREATE = [
    """CREATE TRIGGER billing_invoice_issued_immutable_update
       BEFORE UPDATE ON billing_invoice
       WHEN OLD.status = 'ISSUED'
       BEGIN SELECT RAISE(ABORT, 'Issued invoice is immutable'); END""",
    """CREATE TRIGGER billing_invoice_issued_immutable_delete
       BEFORE DELETE ON billing_invoice
       WHEN OLD.status = 'ISSUED'
       BEGIN SELECT RAISE(ABORT, 'Issued invoice cannot be deleted'); END""",
    """CREATE TRIGGER billing_line_issued_immutable_insert
       BEFORE INSERT ON billing_invoiceline
       WHEN (SELECT status FROM billing_invoice WHERE id = NEW.invoice_id) = 'ISSUED'
       BEGIN SELECT RAISE(ABORT, 'Issued invoice lines are immutable'); END""",
    """CREATE TRIGGER billing_line_issued_immutable_update
       BEFORE UPDATE ON billing_invoiceline
       WHEN (SELECT status FROM billing_invoice WHERE id = OLD.invoice_id) = 'ISSUED'
         OR (SELECT status FROM billing_invoice WHERE id = NEW.invoice_id) = 'ISSUED'
       BEGIN SELECT RAISE(ABORT, 'Issued invoice lines are immutable'); END""",
    """CREATE TRIGGER billing_line_issued_immutable_delete
       BEFORE DELETE ON billing_invoiceline
       WHEN (SELECT status FROM billing_invoice WHERE id = OLD.invoice_id) = 'ISSUED'
       BEGIN SELECT RAISE(ABORT, 'Issued invoice lines are immutable'); END""",
    """CREATE TRIGGER billing_credit_note_immutable_update
       BEFORE UPDATE ON billing_creditnote
       BEGIN SELECT RAISE(ABORT, 'Credit notes are immutable'); END""",
    """CREATE TRIGGER billing_credit_note_immutable_delete
       BEFORE DELETE ON billing_creditnote
       BEGIN SELECT RAISE(ABORT, 'Credit notes cannot be deleted'); END""",
]

SQLITE_DROP = [
    "DROP TRIGGER IF EXISTS billing_invoice_issued_immutable_update",
    "DROP TRIGGER IF EXISTS billing_invoice_issued_immutable_delete",
    "DROP TRIGGER IF EXISTS billing_line_issued_immutable_insert",
    "DROP TRIGGER IF EXISTS billing_line_issued_immutable_update",
    "DROP TRIGGER IF EXISTS billing_line_issued_immutable_delete",
    "DROP TRIGGER IF EXISTS billing_credit_note_immutable_update",
    "DROP TRIGGER IF EXISTS billing_credit_note_immutable_delete",
]

POSTGRES_CREATE = [
    """CREATE OR REPLACE FUNCTION billing_guard_issued_invoice() RETURNS trigger AS $$
       BEGIN
         IF OLD.status = 'ISSUED' THEN
           RAISE EXCEPTION 'Issued invoice is immutable';
         END IF;
         IF TG_OP = 'DELETE' THEN RETURN OLD; END IF;
         RETURN NEW;
       END;
       $$ LANGUAGE plpgsql""",
    """CREATE TRIGGER billing_invoice_issued_immutable
       BEFORE UPDATE OR DELETE ON billing_invoice
       FOR EACH ROW EXECUTE FUNCTION billing_guard_issued_invoice()""",
    """CREATE OR REPLACE FUNCTION billing_guard_issued_invoice_line() RETURNS trigger AS $$
       DECLARE invoice_status varchar(8);
       BEGIN
         IF TG_OP = 'INSERT' THEN
           SELECT status INTO invoice_status FROM billing_invoice WHERE id = NEW.invoice_id;
         ELSE
           SELECT status INTO invoice_status FROM billing_invoice WHERE id = OLD.invoice_id;
         END IF;
         IF invoice_status = 'ISSUED' THEN
           RAISE EXCEPTION 'Issued invoice lines are immutable';
         END IF;
         IF TG_OP = 'DELETE' THEN RETURN OLD; END IF;
         IF TG_OP = 'UPDATE' AND NEW.invoice_id <> OLD.invoice_id THEN
           SELECT status INTO invoice_status FROM billing_invoice WHERE id = NEW.invoice_id;
           IF invoice_status = 'ISSUED' THEN
             RAISE EXCEPTION 'Issued invoice lines are immutable';
           END IF;
         END IF;
         RETURN NEW;
       END;
       $$ LANGUAGE plpgsql""",
    """CREATE TRIGGER billing_line_issued_immutable
       BEFORE INSERT OR UPDATE OR DELETE ON billing_invoiceline
       FOR EACH ROW EXECUTE FUNCTION billing_guard_issued_invoice_line()""",
    """CREATE OR REPLACE FUNCTION billing_guard_credit_note() RETURNS trigger AS $$
       BEGIN RAISE EXCEPTION 'Credit notes are immutable'; END;
       $$ LANGUAGE plpgsql""",
    """CREATE TRIGGER billing_credit_note_immutable
       BEFORE UPDATE OR DELETE ON billing_creditnote
       FOR EACH ROW EXECUTE FUNCTION billing_guard_credit_note()""",
]

POSTGRES_DROP = [
    "DROP TRIGGER IF EXISTS billing_invoice_issued_immutable ON billing_invoice",
    "DROP TRIGGER IF EXISTS billing_line_issued_immutable ON billing_invoiceline",
    "DROP TRIGGER IF EXISTS billing_credit_note_immutable ON billing_creditnote",
    "DROP FUNCTION IF EXISTS billing_guard_issued_invoice()",
    "DROP FUNCTION IF EXISTS billing_guard_issued_invoice_line()",
    "DROP FUNCTION IF EXISTS billing_guard_credit_note()",
]


def apply_immutable_triggers(apps, schema_editor):
    if schema_editor.connection.vendor == "postgresql":
        statements = POSTGRES_CREATE
    elif schema_editor.connection.vendor == "sqlite":
        statements = SQLITE_CREATE
    else:
        return
    with schema_editor.connection.cursor() as cursor:
        for statement in statements:
            cursor.execute(statement)


def remove_immutable_triggers(apps, schema_editor):
    if schema_editor.connection.vendor == "postgresql":
        statements = POSTGRES_DROP
    elif schema_editor.connection.vendor == "sqlite":
        statements = SQLITE_DROP
    else:
        return
    with schema_editor.connection.cursor() as cursor:
        for statement in statements:
            cursor.execute(statement)


class Migration(migrations.Migration):
    dependencies = [("billing", "0001_initial")]
    operations = [migrations.RunPython(apply_immutable_triggers, remove_immutable_triggers)]

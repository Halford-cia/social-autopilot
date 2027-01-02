"""Email to Hank through the Mini user's Apple Mail."""

import json
import subprocess

# Mail.app uses the Mini user's existing outgoing account. Read the message as data from stdin.
# Neither the recipient nor customer text appears in process arguments, logs or GitHub issues.
MAIL_SCRIPT = """
ObjC.import('Foundation');
const data = $.NSFileHandle.fileHandleWithStandardInput.readDataToEndOfFile;
const note = JSON.parse(ObjC.unwrap($.NSString.alloc.initWithDataEncoding(data, $.NSUTF8StringEncoding)));
const mail = Application('Mail');
const msg = mail.OutgoingMessage({subject: note.subject, content: note.body, visible: false});
mail.outgoingMessages.push(msg);
msg.toRecipients.push(mail.ToRecipient({address: note.to}));
if (!msg.send()) throw Error('Mail did not accept the notification');
"""


def valid_address(recipient):
    return isinstance(recipient, str) and recipient.count("@") == 1 and not any(c.isspace() or c in "<>,;" for c in recipient)


def send_email(recipient, subject, body):
    if not valid_address(recipient):
        raise ValueError("Set notificationEmail to Hank's mailbox")
    subprocess.run(
        ["/usr/bin/osascript", "-l", "JavaScript", "-e", MAIL_SCRIPT],
        input=json.dumps({"to": recipient, "subject": subject, "body": body}).encode(),
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=60, check=True,
    )


def queue_email(store, subject, body, *, once=None, daily=False, only=None):
    """Keep an operational email in the ledger until Mail takes it. `once`: never queue this key again.
    daily: about a state that can end. only: (a preview's code, the states of it in which the email is still true)."""
    if once is not None:
        if once in store.data["mailed"]:
            return
        store.data["mailed"][once] = True
    store.data["outbox"].append(dict(subject=subject, body=body, once=once, daily=daily, only=only))
    store.save()


def forget_daily(store):
    """At the start of a cycle: a daily email that Mail never took is written again by this cycle, if it is still true."""
    for note in [n for n in store.data["outbox"] if n["daily"]]:
        store.data["mailed"].pop(note["once"], None)
        store.data["outbox"].remove(note)


def flush(store, recipient):
    states = {preview["code"]: preview["state"] for preview in store.data["previews"]}
    while store.data["outbox"]:
        note = store.data["outbox"][0]
        if not note["only"] or states.get(note["only"][0]) in note["only"][1]:
            send_email(recipient, note["subject"], note["body"])
        store.data["outbox"].pop(0)
        store.save()

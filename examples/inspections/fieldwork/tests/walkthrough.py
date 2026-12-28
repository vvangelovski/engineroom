"""
From an empty queue to a saved inspection over HTTP, with a third result in the middle. What
someone picks and writes is here, and the consumer knows none of it.
"""

import json
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

from django.test import LiveServerTestCase, override_settings

from ..consumer import Consumer, Refused
from .base import PREFIX, FieldCase
from .definitions import third_result


# Django's live server also serves files, and the example has no addresses for those.
@override_settings(STATIC_URL="/static/", MEDIA_URL="/media/")
class LiveCase(FieldCase, LiveServerTestCase):
    pass


def http_sender(address, token):
    # Not through a proxy, since this is our own computer.
    opener = build_opener(ProxyHandler({}))

    def send(method, path, body=None):
        request = Request(
            f"{address}{PREFIX}{path}",
            data=body and body.encode(),
            method=method,
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
            },
        )
        try:
            with opener.open(request, timeout=10) as answer:
                return answer.status, answer.read().decode()
        except HTTPError as error:
            with error:
                return error.code, error.read().decode()

    return send


def walk(case, address, show):
    """``case`` is a ``FieldCase``. Returns every request and answer."""
    exchanged = []

    def consumer_of(user):
        send = http_sender(address, case.token(user))

        def recorded(method, path, body=None):
            status, text = send(method, path, body)
            exchanged.append((method, path, body and json.loads(body), status, text))
            return status, text

        return Consumer(recorded)

    def form(draft):
        for control in draft.controls:
            options = f": {', '.join(control.shown_options)}" if control.options else ""
            show(f"    {control.label}{' (required)' * control.required}{options}")

    show("1. A contractor, who isn't let in")
    try:
        consumer_of(case.contractor).sync()
    except Refused as refused:
        show(f"  Refused: {refused.code}")
    show("2. A technician without jobs")
    consumer = consumer_of(case.technician)
    consumer.sync()
    (resource,) = consumer.resources
    key = resource["key"]
    show(f"  {resource['label']}: {len(consumer.records(key))} records")
    show(f"  Known in advance: {', '.join(a['label'] for a in resource['actions'])}")
    show("3. A supervisor assigns a job, and another one is already done")
    job = case.work_order("Lift")
    case.give(job, case.technician)
    case.work_order("Pump", case.technician, status="awaiting_review")
    consumer.sync()
    for record in consumer.records(key):
        show(f"  {record['values']}, can: {record['actions'] or 'nothing'}")
    record_id = str(job.pk)
    draft = consumer.open(key, record_id, "inspect")
    form(draft)
    show(
        "4. The server gets a third result. The version and the consumer stay as they are"
    )
    with third_result():
        consumer.sync()
        draft = consumer.reopen(draft)
        form(draft)
        show("5. Unable to access, without notes")
        draft.fill({"Result": "Unable to access"}.get)
        try:
            consumer.submit(draft)
        except Refused as refused:
            show(f"  Refused: {refused.code} {draft.errors}")
            show(f"  Still there: {draft.answers}")
        show("6. With notes")
        draft.fill({"Notes": "The gate is locked"}.get)
        receipt = consumer.submit(draft)
        show(f"  {receipt['outcome']}, revision {receipt['revision']}")
        show("7. The same command again, as if the answer had got lost")
        show(f"  The same receipt: {consumer.submit(draft) == receipt}")
        consumer.sync()
        (now,) = [r for r in consumer.records(key) if r["id"] == record_id]
        show(f"  {now['values']}, can: {now['actions'] or 'nothing'}")
    return exchanged

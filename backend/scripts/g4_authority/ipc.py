"""Bounded JSON IPC without caller-supplied identity or credentials."""
from dataclasses import asdict
import json
from secrets import token_hex
from threading import BoundedSemaphore
from time import monotonic

from scripts.earth_search_g4_probe import ProbeError
from .model import Request, VERSION, canonical, identifier

MAX_MESSAGE = 16 * 1024
FIELDS = {'submit': {'proposal'}, 'review': {'plan_id', 'fingerprint'},
          'approve': {'plan_id', 'fingerprint'}, 'claim': {'plan_id', 'fingerprint', 'nonce'},
          'status': {'plan_id', 'fingerprint'}, 'revoke': {'plan_id', 'fingerprint'},
          'reject': {'plan_id', 'fingerprint'},
          'complete': {'plan_id', 'fingerprint'},
          'execute': {'plan_id', 'fingerprint', 'operation', 'asset', 'first', 'last'}}


def unique_fields(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('Duplicate field')
        result[key] = value
    return result


def reject_constant(_):
    raise ValueError('Unsupported JSON number')


def decode(frame):
    if type(frame) is not bytes or not 0 < len(frame) <= MAX_MESSAGE:
        raise ProbeError('IPC_SIZE')
    try:
        message = json.loads(frame.decode('utf-8'), object_pairs_hook=unique_fields,
                             parse_constant=reject_constant)
    except (UnicodeError, ValueError, RecursionError):
        raise ProbeError('IPC_MESSAGE_INVALID') from None
    if (type(message) is not dict or set(message) != {'version', 'request_id', 'op', 'parameters'}
            or type(message['version']) is not int or message['version'] != VERSION
            or not identifier(message['request_id']) or type(message['op']) is not str
            or message['op'] not in FIELDS or type(message['parameters']) is not dict
            or set(message['parameters']) != FIELDS[message['op']]):
        raise ProbeError('IPC_MESSAGE_INVALID')
    return message


class Dispatcher:
    def __init__(self, authority):
        self.authority = authority

    def dispatch(self, frame, peer):
        audit_id = token_hex(16)
        request_id = None
        op = 'invalid'
        try:
            message = decode(frame)
            request_id, op, params = (message[k] for k in ('request_id', 'op', 'parameters'))
            self.authority.ledger.event(audit_id, op, 'RECEIVED')
            result = self.invoke(peer, op, request_id, params)
            status = 'OK'
        except ProbeError as error:
            result = None
            status = error.code
        except (OSError, TimeoutError, ConnectionError):
            result = None
            status = 'SERVICE_UNAVAILABLE'
        try:
            self.authority.ledger.event(audit_id, op, status)
        except ProbeError:
            result, status = None, 'STATE_UNTRUSTED'
        return canonical({'version': VERSION, 'request_id': request_id, 'audit_id': audit_id,
                          'status': status, 'result': result})

    def invoke(self, peer, op, request_id, params):
        if op == 'submit':
            return self.authority.prepare(peer, params['proposal'])
        plan_id, fingerprint = params['plan_id'], params['fingerprint']
        if op == 'approve':
            return asdict(self.authority.approve(peer, plan_id, fingerprint))
        if op == 'claim':
            return self.authority.claim(peer, plan_id, fingerprint, params['nonce'])
        if op == 'execute':
            request = Request(request_id, params['operation'], params['asset'], params['first'], params['last'])
            return self.authority.execute(peer, plan_id, fingerprint, request)
        return getattr(self.authority, op)(peer, plan_id, fingerprint)


class TestableHost:
    """Channel must authenticate the peer independently of the JSON frame."""

    __test__ = False

    def __init__(self, dispatcher, *, concurrent=4, read_timeout=2, write_timeout=2):
        self.dispatcher = dispatcher
        self.slots = BoundedSemaphore(concurrent)
        self.read_timeout = read_timeout
        self.write_timeout = write_timeout

    def handle(self, channel):
        if not self.slots.acquire(blocking=False):
            channel.close()
            raise ProbeError('IPC_BUSY')
        try:
            deadline = monotonic() + self.read_timeout
            frame = channel.receive_frame(MAX_MESSAGE, deadline)
            if monotonic() >= deadline:
                raise ProbeError('IPC_TIMEOUT')
            peer = channel.authenticated_peer()
            reply = self.dispatcher.dispatch(frame, peer)
            if len(reply) > MAX_MESSAGE:
                raise ProbeError('IPC_SIZE')
            channel.send_frame(reply, monotonic() + self.write_timeout)
        except TimeoutError:
            raise ProbeError('IPC_TIMEOUT') from None
        except (OSError, EOFError):
            raise ProbeError('IPC_DISCONNECTED') from None
        finally:
            try:
                channel.close()
            finally:
                self.slots.release()

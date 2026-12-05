"""Authority lifecycle. The IPC client supplies neither approval logic nor I/O."""
from secrets import token_hex
from time import time

from scripts.earth_search_g4_probe import ProbeError
from .model import APPROVAL_SECONDS, Approval, Peer, Plan, identifier, windows_sid


class Authority:
    """Owned by the trusted host. Ordinary clients interact via the IPC dispatcher."""

    def __init__(self, ledger, *, policy, client_sids, approver_sids, executor=None, clock=time):
        if (not identifier(policy, 64) or not client_sids or not approver_sids
                or any(not windows_sid(sid) for sid in (*client_sids, *approver_sids))
                or ledger.policy != policy or (executor is not None and executor.policy != policy)):
            raise ProbeError('BLOCKED_CONFIGURATION')
        self.ledger = ledger
        self.policy = policy
        self.client_sids = frozenset(client_sids)
        self.approver_sids = frozenset(approver_sids)
        self.executor = executor
        self.clock = clock

    def require_client(self, peer):
        if type(peer) is not Peer or peer.sid not in self.client_sids:
            raise ProbeError('BLOCKED_IDENTITY')

    def require_approver(self, peer):
        if type(peer) is not Peer or peer.sid not in self.approver_sids or not peer.elevated:
            raise ProbeError('BLOCKED_APPROVER')

    def prepare(self, peer, proposal):
        self.require_client(peer)
        plan = Plan.normalize(proposal, self.policy)
        if self.executor is not None:
            self.executor.validate_plan(plan)
        plan_id = token_hex(16)
        self.ledger.draft(plan_id, peer.binding, plan, self.clock)
        return {'plan_id': plan_id, 'fingerprint': plan.fingerprint, 'state': 'DRAFT'}

    @staticmethod
    def check_id(plan_id, fingerprint):
        if not identifier(plan_id) or not identifier(fingerprint, 64):
            raise ProbeError('PLAN_INVALID')

    def review(self, peer, plan_id, fingerprint):
        self.require_approver(peer)
        self.check_id(plan_id, fingerprint)
        return self.ledger.review(plan_id, fingerprint, self.clock)

    def approve(self, peer, plan_id, fingerprint):
        self.require_approver(peer)
        self.check_id(plan_id, fingerprint)
        nonce = token_hex(32)
        expires = self.ledger.issue(plan_id, fingerprint, nonce, APPROVAL_SECONDS, self.clock)
        return Approval(plan_id, fingerprint, nonce, expires)

    def claim(self, peer, plan_id, fingerprint, nonce):
        self.require_client(peer)
        self.check_id(plan_id, fingerprint)
        if not identifier(nonce, 64):
            raise ProbeError('BLOCKED_NONCE')
        self.ledger.claim(plan_id, fingerprint, peer.binding, nonce, self.clock)
        return {'state': 'CLAIMED'}

    def status(self, peer, plan_id, fingerprint):
        self.require_client(peer)
        self.check_id(plan_id, fingerprint)
        return self.ledger.status(plan_id, fingerprint, peer.binding, self.clock)

    def revoke(self, peer, plan_id, fingerprint):
        self.require_approver(peer)
        self.check_id(plan_id, fingerprint)
        self.ledger.revoke(plan_id, fingerprint, self.clock)
        return {'state': 'REVOKED'}

    def reject(self, peer, plan_id, fingerprint):
        self.require_approver(peer)
        self.check_id(plan_id, fingerprint)
        self.ledger.reject(plan_id, fingerprint, self.clock)
        return {'state': 'REJECTED'}

    def execute(self, peer, plan_id, fingerprint, request):
        self.require_client(peer)
        self.check_id(plan_id, fingerprint)
        if self.executor is None:
            raise ProbeError('BLOCKED_TRANSPORT_UNPROVEN')
        return self.executor.execute(self.ledger, plan_id, fingerprint, peer.binding, request, self.clock)

    def complete(self, peer, plan_id, fingerprint):
        self.require_client(peer)
        self.check_id(plan_id, fingerprint)
        self.ledger.complete(plan_id, fingerprint, peer.binding, self.clock)
        return {'state': 'COMPLETED'}

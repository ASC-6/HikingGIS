"""Service-side adapter to the existing bounded HTTP reader."""
from hashlib import sha256
from pathlib import Path
from types import MappingProxyType

from scripts.earth_search_g4_live_transport import AnonymousTransport, Deadline, Receipt
from scripts.earth_search_g4_probe import ASSETS, CATALOGUE_HOST, ITEM_URL, ProbeError, Target, asset_target
from .budget import Budget, BudgetedBody
from .model import digest

PRE_BODY_REJECTIONS = frozenset({'FAIL_RANGE', 'FAIL_LENGTH', 'FAIL_HTTP', 'FAIL_FRAMING', 'FAIL_ENCODING',
                                 'FAIL_RATE_LIMIT', 'FAIL_UPSTREAM', 'BLOCKED_REDIRECT', 'BLOCKED_AUTH'})


def execution_policy(targets, authority_config=None):
    root = Path(__file__).resolve().parent
    paths = sorted(root.glob('*.py'))
    paths.extend(root.parent / name for name in ('earth_search_g4_live_transport.py', 'earth_search_g4_probe.py'))
    sources = [(path.name, sha256(path.read_bytes()).hexdigest()) for path in paths]
    return digest({'sources': sources, 'targets': {key: (t.host, t.href) for key, t in targets.items()},
                   'configuration': 'g4-authority-v1', 'authority': authority_config})


class ProtectedExecutor:
    """Only a trusted host can supply a connector and an independently verified target map."""

    def __init__(self, connect, targets):
        if not callable(connect) or any(key not in ASSETS or type(target) is not Target
                                        or asset_target(target.href) != target for key, target in targets.items()):
            raise ProbeError('BLOCKED_CONFIGURATION')
        self._connect = connect
        self._targets = MappingProxyType(dict(targets))
        self.policy = execution_policy(self._targets)

    def validate_plan(self, plan):
        if plan.policy != self.policy or not set(plan.heads).union(span[0] for span in plan.ranges) <= self._targets.keys():
            raise ProbeError('BLOCKED_HOST')

    def execute(self, ledger, plan_id, fingerprint, subject, request, clock):
        if request.operation == 'item':
            target = Target(CATALOGUE_HOST, ITEM_URL)
        else:
            target = self._targets.get(request.asset)
            if target is None:
                raise ProbeError('BLOCKED_HOST')
        budget = Budget(ledger, clock)
        slot = budget.reserve(plan_id, fingerprint, subject, request)
        reliable = False
        receipt = Receipt(requested_body=slot.bytes_reserved)
        outcome = 'OK'
        try:
            budget.checkpoint(slot)
            remaining = slot.run_until - clock()
            if remaining <= 0:
                raise ProbeError('EXPIRED')
            deadline = Deadline(remaining)

            def connect(host, time_limit, timeout):
                budget.checkpoint(slot)
                return self._connect(host, time_limit, timeout)

            transport = AnonymousTransport(connect, deadline, body_meter=BudgetedBody(budget, slot))
            interval = (request.first, request.last) if request.operation == 'range' else None
            transport.exchange(request.operation, target, receipt, requested=interval)
            reliable = True
        except ProbeError as error:
            outcome = error.code
            reliable = outcome in PRE_BODY_REJECTIONS and receipt.body_reads == 0
        finally:
            received = budget.settle(slot, reliable=reliable)
        return {'outcome': outcome, 'http_status': receipt.status, 'body_bytes': received}

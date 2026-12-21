"""Keep managed Redpanda segment preallocation suitable for small dev topics."""
import time

import fenced_model as m
import fenced_observe as observer
from fenced_managed_services import Adapter as Managed

PROPERTY = 'segment_fallocation_step'
VALUE = '4096'
ATTEMPTS = 5


class Adapter(Managed):
    def __init__(self, environment):
        super().__init__(environment, 'redpanda', m.catalog()['redpanda'])

    def initialize_service(self):
        # Never put mutations in ready(): status and session admission use it too.
        super().ready()
        cid = self.env.resource(self.key)['id']

        def config(action, *args):
            try:
                return self.env.docker.call(
                    'container', 'exec', cid, 'timeout', '-k', '2', '10',
                    'rpk', 'cluster', 'config', action, PROPERTY, *args,
                    '-X', 'admin.hosts=127.0.0.1:9644').strip()
            except observer.InspectionError as exc:
                raise observer.InspectionError(
                    'redpanda: ' + PROPERTY + ' configuration ' + action +
                    ' failed; retry fenced service init redpanda --env NAME') from exc

        def read(expected=None):
            # Kafka readiness can precede Admin API availability/config propagation.
            for attempt in range(ATTEMPTS):
                try:
                    value = config('get')
                    if value.isascii() and value.isdecimal() and (expected is None or value == expected):
                        return value
                except observer.InspectionError:
                    if attempt + 1 == ATTEMPTS:
                        raise
                if attempt + 1 < ATTEMPTS:
                    time.sleep(1)
            raise observer.InspectionError('redpanda: ' + PROPERTY +
                ' read-back mismatch; expected 4096; retry fenced service init redpanda --env NAME')

        if read() != VALUE:
            config('set', VALUE)
            read(VALUE)

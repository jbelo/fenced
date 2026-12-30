"""Docker log retention for long-lived Fenced containers.

Creation-time policy only: existing containers are never replaced for log drift.
"""

ARGS = ('--log-driver', 'json-file', '--log-opt', 'max-size=10m',
        '--log-opt', 'max-file=3')

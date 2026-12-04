#!/usr/bin/env bash
printf "%s\n" "Direct-container schema init is retired. Declare cassandra.init; run fenced create --env NAME then fenced service init cassandra --env NAME." >&2
exit 2

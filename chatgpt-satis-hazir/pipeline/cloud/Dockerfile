ARG BASE_IMAGE
FROM ${BASE_IMAGE}
COPY kanus_go_bridge.py gce_start_guard.py lease_observation.py provider_native_output.py provider_output_recovery.py gunicorn.conf.py kanus_go_target.json /app/
COPY inference_lifecycle.py /app/

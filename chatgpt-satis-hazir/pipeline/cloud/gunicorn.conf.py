"""Add only the managed Go-owner namespace; keep the existing WSGI app."""


def post_worker_init(worker):
    from kanus_go_bridge import wrap

    worker.wsgi = wrap(worker.wsgi)

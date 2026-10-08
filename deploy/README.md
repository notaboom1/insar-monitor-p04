# Deployment boundaries

`Dockerfile` is the retained local metadata API recipe. It is not an ISCE2/StaMPS/MintPy image,
a production deployment, or proof that Docker was built. From repository root:

```bash
docker build -f deploy/Dockerfile -t insar-monitor:0.3.0 .
docker run --rm -p 127.0.0.1:8000:8000 insar-monitor:0.3.0
```

This illustrative local container does not mount persistent evidence; container-local runs
are lost when `--rm` removes it. Configure a writable persistent volume before using it for
retained validation. Do not bake credentials or private AOIs into the image.
`.dockerignore` excludes secrets/data/reports from this build context.

TODO P2.1/P2.4, approved source A1-A4: separate acquisition, ISCE2, StaMPS, MintPy,
geodesy and forecast images; PostgreSQL/PostGIS; Celery/RabbitMQ; S3-compatible storage;
image digests, persistent storage, quotas, cancellation, auth/TLS and audit/retention.
No fabricated engine image tags, ready-looking compose services or unapproved substitutes
are supplied. Exact engine builds need their own compatibility/licensing validation.

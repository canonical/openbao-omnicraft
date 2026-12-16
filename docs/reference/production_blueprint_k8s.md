# Production blueprint (k8s)

This document outlines recommendations for operating OpenBao in a production environment.

```{image} ../images/production_blueprint_k8s.png
:alt: Production Blueprint
:align: center
```

## Infrastructure

Please follow the [OpenBao project reference](https://developer.hashicorp.com/vault/tutorials/day-one-raft/raft-reference-architecture#hardware-sizing-for-vault-servers) to deploy the OpenBao charms on hosts of appropriate size for your deployment.

## High Availability

OpenBao should be deployed with a total of **5 units**.

## Observability

OpenBao should be integrated with Canonical Observability Stack:

- OpenBao should be integrated with OpenTelemetry Collector using the `cos-agent` charm relation interface.
- OpenTelemetry Collector should be integrated with COS using the `logging`, `send-remote-write`, and `grafana-dashboards-provider` charm relation interfaces.

## Storage

The OpenBao charm declares minimum storage sizes for its volumes. Juju will provision
at least these amounts when deploying.

```{important}
Storage declarations cannot be changed after deployment on Kubernetes.
```

The charm defines the following storage volumes:

| Storage name | Purpose                                | Minimum size         |
| ------------ | -------------------------------------- | -------------------- |
| `openbao`    | Raft data directory                    | Juju default (1G)    |
| `certs`      | TLS certificates                       | 5M                   |
| `config`     | OpenBao configuration files            | 5M                   |
| `tmp`        | Scratch space for backup restores      | 5G                   |

You can provision **larger** volumes at deploy time using the `--storage` flag:

```shell
juju deploy openbao --channel=2/edge --trust \
  --storage openbao=50G \
  --storage tmp=10G
```

Note that some filesystems (e.g. XFS) enforce a minimum allocation unit larger than
the declared minimums. In such cases, use the `--storage` flag to specify sizes
compatible with your filesystem.

## Backup and Restore

OpenBao should be integrated with an S3 provider to conduct regular backup operations.

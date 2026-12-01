# Architecture

```mermaid
flowchart LR
  C[Client: encrypt / tokenize] -->|ciphertext + opaque tokens| CO[Coordinator: FastAPI]
  CO --> DB[(Postgres: files, index, placements, nodes)]
  CO -->|replicas / shards| N1[Node n1 z1]
  CO --> N2[Node n2 z1]
  CO --> N3[Node n3 z2]
  CO --> N4[Node n4 z2]
  CO --> N5[Node n5 z3]
```

- **Client** does all cryptography: PBKDF2-HMAC-SHA256 (600k iterations) →
  HKDF-derived keys for encryption, names, search tokens, and auth.
  AES-256-GCM with a random 96-bit nonce and `file_id` as associated data.
  The password and encryption keys never leave the client; the server stores
  only a salted hash of the auth key.
- **Coordinator** is a stateless FastAPI service over Postgres. It runs the
  redundancy strategy over ciphertext, tracks placements (the source of truth
  for what should exist where), node health, and repair.
- **Storage nodes** are dumb blob stores (`PUT/GET/HEAD/DELETE /blobs/{key}`),
  each labelled with a zone.
- **Placement:** consistent hashing (128 vnodes/node) with a zone-aware walk —
  replicas/shards prefer distinct zones, then fill from any unused node.
- **Strategies:** replication (R=3, W=2) and erasure coding (k=3, m=2, write
  quorum k+1) behind one interface, matched so both survive 2 node losses for
  reads and 1 for writes.

Known limitation: the coordinator and its database are a single point of
failure. Fault tolerance applies to the storage tier.

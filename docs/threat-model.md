# Threat model

## Adversaries

- **Honest-but-curious coordinator:** follows the protocol but tries to learn
  from stored data.
- **Single compromised storage node:** sees only the ciphertext units it holds.
- **Network observer:** sees traffic metadata (and, in local/plain-HTTP runs,
  ciphertext and tokens — never plaintext).

## What the server learns (leakage profile — state this plainly)

- Ciphertext sizes, file counts, upload/download timing.
- Deterministic keyword tokens leak: **search pattern** (the same query
  repeats), **access pattern** (which files match a query), and **keyword
  frequency distribution**. These enable leakage-abuse attacks in the style of
  Islam et al. (2012) and Cash et al. (2015).
- Encrypted file names/metadata reveal nothing beyond length.

## What is protected

- File contents and names: AES-256-GCM under client-only keys; tampering or
  blob-swapping between files fails tag verification (AAD = file_id).
- Keywords: only HMAC-SHA256 tokens leave the client.
- Password: only a derived auth key is sent; the server stores a salted hash.

## Explicit non-goals

- Malicious-coordinator integrity beyond GCM tag checks.
- Access-pattern hiding, traffic analysis resistance, multi-keyword search.
- Network-level confidentiality in local Docker runs (no TLS locally).

# Multi-cloud with local emulators (Phase 6)

ATLAS can run Terraform against **local stand-ins** for AWS and Google Cloud, and offers an Azure storage emulator. They run in Docker on your computer. **No real cloud account is used, no real credentials are stored or passed, and nothing can cost money.**

| Cloud | Emulator (free, open source) | Terraform support | What is emulated |
|---|---|---|---|
| AWS | [Moto](https://github.com/getmoto/moto) (Apache-2.0) | **Yes** (`aws-local`) | S3, IAM, SQS, SNS, DynamoDB, EC2 objects and many more, in memory |
| Google Cloud | [fake-gcs-server](https://github.com/fsouza/fake-gcs-server) (BSD-2) | **Yes**, storage only (`gcp-local`) | Cloud Storage buckets and objects. No other Google service |
| Azure | [Azurite](https://github.com/Azure/Azurite) (MIT) | **No** | Blob data API only |

**Why Azure is not usable from Terraform.** The `azurerm` provider creates storage accounts and everything else through Azure's management API (ARM). Azurite only implements the blob *data* API, and no free emulator implements ARM. Azurite is provided so applications can be tested against blob storage, and it shows on the **Cloud** page, but a Terraform target cannot use it. The Azure Terraform workflow needs a real subscription, which this project deliberately does not use.

## Using it

1. Start the worker and the emulators:
   ```powershell
   scripts\worker.ps1 start
   scripts\cloud.ps1 start
   ```
   (`scripts/cloud.sh` on Linux/macOS; `stop`, `reset`, `logs` and `status` also exist.)
2. The **Cloud** page in the sidebar shows which emulators are running.
3. On a project page, add a Terraform target and choose **Where it runs: Local emulator**. Plan, review, approve and apply exactly as in [INFRASTRUCTURE.md](INFRASTRUCTURE.md).

The first start pulls about 1.2 GB of images (Moto is the large one). They are pinned by digest in `docker-compose.yml`; set `MOTO_IMAGE`, `FAKE_GCS_IMAGE` or `AZURITE_IMAGE` in `.env` to change them.

## What ATLAS sets for you

For an `aws-local` target the run container is attached to the emulator network and receives:

```
AWS_ENDPOINT_URL=http://moto:5000   AWS_ACCESS_KEY_ID=test   AWS_SECRET_ACCESS_KEY=test   AWS_DEFAULT_REGION=us-east-1
```

For `gcp-local`:

```
GOOGLE_STORAGE_CUSTOM_ENDPOINT=http://fake-gcs:4443/storage/v1/   GOOGLE_OAUTH_ACCESS_TOKEN=fake-local-token   GOOGLE_PROJECT=local-project
```

These are fixed dummy values that the emulators accept. Your Terraform code needs **no emulator-specific endpoints** for Google (`provider "google" {}` is enough). For AWS, the provider block needs three arguments, because the emulator has no wildcard DNS. They were found by running the real provider against Moto, and without them applies fail with "no such host":

```hcl
provider "aws" {
  s3_use_path_style           = true  # buckets are reached as moto:5000/<bucket>, not <bucket>.moto
  skip_credentials_validation = true  # otherwise the provider learns an account id and builds <id>.moto host names
  skip_requesting_account_id  = true
}
```

Remove these three lines when you later point the same code at real AWS.

**Google locations.** fake-gcs-server reports every bucket as `US-CENTRAL1`. Use `location = "US-CENTRAL1"`; with `"US"` Terraform sees a difference on every plan and wants to replace the bucket.

## Isolation

- Emulators are on their own Docker network (`atlas-cloud`). PostgreSQL, Redis and the ATLAS API are **not** on it, so Terraform code cannot reach them through it. The network is not `internal`, because providers must be downloaded.
- Emulators publish **no ports** on your computer, run with all capabilities dropped and `no-new-privileges`, and have memory limits.
- A run is refused, with an explanation, if the emulator for its target is not running.
- A target's **environment cannot be changed** after it is created. Its state describes resources in one emulator.

## Limits and behaviour you should know

- **Emulator data is in memory.** Stopping or resetting an emulator empties it, but Terraform's state (stored in ATLAS) still remembers the resources. The next plan notices they are gone and proposes to create them again. That is expected and harmless.
- Emulators are *approximations*. Moto and fake-gcs-server do not behave exactly like the real services, so a plan that works here can still fail on the real cloud (permissions, quotas, eventual consistency, features not emulated).
- A failed apply is safe to retry: ATLAS keeps the state, so Terraform continues from what was created (seen in testing, when the AWS settings above were missing).
- Only Cloud Storage is emulated for Google, and only the blob data API for Azure.
- **Real clouds are not supported yet.** Using a real AWS, Azure or GCP account needs credentials stored in ATLAS. I did not build that: it cannot be verified without a real account, and your rules for this project exclude company accounts. When you want it, it should be built with your personal account, encrypted credentials per project, and narrowly scoped keys. Until then, do not paste cloud credentials into a repository or `.env`.

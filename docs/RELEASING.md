# Releasing

1. Set the version in `backend/app/main.py`, `frontend/package.json` and `frontend/package-lock.json`, and add a section to `CHANGELOG.md`.
2. Commit, push to `main` and wait for the **tests** workflow to pass (tests, secret scan, dependency scan).
3. Tag the commit and push the tag:

```bash
git tag -a v1.0.0 -m "ATLAS 1.0.0"
git push origin v1.0.0
```

The **release** workflow runs the same checks again and then publishes `atlas-backend`, `atlas-worker` and `atlas-frontend` with that version to `ghcr.io/<owner>/`. It refuses a tag that does not match the version in the code. New packages are private until you change that on GitHub.

`docker-compose.yml` builds the images from source and does not pull these; they are for running ATLAS elsewhere or keeping a fixed copy of a release.

## Choosing a licence

The repository has no `LICENSE` file, which means others may read it but not reuse it. Add one before inviting contributions; which licence is the owner's decision.

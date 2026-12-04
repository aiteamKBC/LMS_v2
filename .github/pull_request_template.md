## What and why

<!-- One or two sentences. Link the issue or ticket if there is one. -->

## How it was tested

<!-- Tests added/run, manual checks. -->

### Security
- [ ] No secrets, keys or personal data in the code, tests or this description
- [ ] New or changed views check that the user may access *this* learner/record (not only that someone is signed in)
- [ ] Raw SQL uses parameters (`%s`), never f-strings
- [ ] File uploads/downloads: size, content type and access are checked
- [ ] Infrastructure changes are made in Terraform (LMS_infrastructure), not in the AWS console

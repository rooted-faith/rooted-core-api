# Production store review sign-in

`POST /api/v1/auth/otp` accepts the existing email body. For a [configured store reviewer](../operations/store-review.md), `deliveryMode` is `fixed` and no email is sent. Otherwise normal email delivery applies in production. The server selects the mode. Codes never appear in responses.

`POST /api/v1/auth/otp/verify` uses the existing email and code body. A review challenge allows one attempt, including a wrong code. Request again after a generic 401. The usual request quota (429), expiry and member token response apply. Verification checks fresh policy, credential and private membership again. Fixed verification cannot create an account.

Pinned reviewers cannot create Fellowships or join other Fellowships. Other users cannot enter the pinned Fellowship by invitation. Boundary violations return 403 with the existing Fellowship permission error.

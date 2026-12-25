"""Solve jobs between the API and the workers.

A job's life (see DESIGN.md, "Distributed systems"):

1. The API derives the job id from the problem (``stepsolve_core.jobs.solution_key``),
   so the same problem always gets the same id. It looks in the Redis cache, then in
   Postgres. On a miss it creates the job in DynamoDB with a conditional write: only
   the first request for a problem creates it, and later ones join it.
2. The API sends the job to SQS. A worker receives it and *claims* it in DynamoDB,
   again conditionally, so a duplicate delivery never runs twice at once.
3. The worker solves it in the sandbox, saves the answer (Postgres, Redis, DynamoDB)
   and only then deletes the message. A worker that dies mid-job never deletes it:
   SQS hands it out again once its visibility timeout passes.
4. A job that keeps crashing workers is moved to the dead-letter queue by SQS after
   ``maxReceiveCount`` deliveries.
"""

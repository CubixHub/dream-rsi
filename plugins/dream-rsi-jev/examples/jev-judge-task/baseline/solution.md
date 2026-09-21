# Retry policy for the payment webhook consumer (baseline)

We retry failed webhook deliveries up to 3 times with a fixed 5 second delay. Each webhook carries an
event id; before applying a payment we check whether the id exists in the `applied_events` table and skip
it if so. Errors are logged.

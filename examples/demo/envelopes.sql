-- Demo only: money left per envelope.
SELECT name, envelope_limit - spent AS money_left
FROM envelope
ORDER BY name;

SELECT b.id AS booking_id,
       r.number AS room,
       b.status,
       CAST(now() AS date) - CAST(b.updated_at AS date) AS days_pending
FROM bookings b
JOIN rooms r ON r.id = b.room_id
WHERE b.status = 'pending'
  AND b.updated_at < now() - interval '7 days'
ORDER BY b.id

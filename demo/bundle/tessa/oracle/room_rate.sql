SELECT r.number AS room, r.floor, CAST(rr.base AS double precision) AS rate
FROM rooms r
JOIN room_rates rr ON rr.floor = r.floor
WHERE r.number = :room
ORDER BY r.number

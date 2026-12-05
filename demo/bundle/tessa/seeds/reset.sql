DELETE FROM bookings;
DELETE FROM issues;
DELETE FROM room_rates;
DELETE FROM rooms;

INSERT INTO rooms (id, number, floor, status) VALUES
    (1, '20001', 2, 'clean'),
    (2, '20002', 2, 'dirty'),
    (3, '20003', 2, 'dirty'),
    (4, '20004', 2, 'clean'),
    (5, '20005', 3, 'dirty'),
    (6, '20006', 3, 'clean'),
    (7, '20007', 3, 'clean'),
    (8, '20008', 3, 'clean');

INSERT INTO issues (id, room_id, description, status, created_at) VALUES
    (9101, 3, 'shower leaks', 'open', '2026-09-01T08:00:00Z'),
    (9102, 3, 'light flickers', 'open', '2026-09-02T08:00:00Z'),
    (9103, 5, 'tv remote missing', 'open', '2026-09-03T08:00:00Z'),
    (9104, 1, 'door sticks', 'closed', '2026-09-04T08:00:00Z'),
    (9105, 7, 'air conditioning is noisy', 'closed', '2026-09-05T08:00:00Z');

INSERT INTO room_rates (floor, base) VALUES
    (2, 89.34),
    (3, 104.76);

INSERT INTO bookings (id, room_id, status, updated_at) VALUES
    (7001, 1, 'confirmed', '2026-09-06T10:00:00Z'),
    (7002, 4, 'checked_in', '2026-09-07T14:00:00Z'),
    (7003, 6, 'checked_out', '2026-09-08T11:00:00Z'),
    (7004, 7, 'cancelled', '2026-09-09T09:00:00Z'),
    (7005, 8, 'pending', '2026-08-01T09:00:00Z');

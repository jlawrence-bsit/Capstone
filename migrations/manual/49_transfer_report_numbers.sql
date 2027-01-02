-- Transfer Report numbers with two digits: PTR-2027-0001 becomes PTR-2027-01; the order stays the same. After 99 transfers in a year the number
-- goes on with three digits (PTR-2027-100). Safe to run more than once. Run after 48_equipment_transfer_files.sql.
BEGIN;

UPDATE equipment_transfers
    SET report_number = LEFT(report_number, 9) || LPAD(SUBSTRING(report_number FROM 10)::INTEGER::TEXT, GREATEST(2, LENGTH(SUBSTRING(report_number FROM 10)::INTEGER::TEXT)), '0')
    WHERE report_number ~ '^PTR-[0-9]{4}-0[0-9]{3}$';

COMMIT;

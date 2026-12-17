-- A local preview preference grants no permission to run a move.
CREATE TABLE mac_care_screenshot_naming (
    singleton_id INTEGER PRIMARY KEY CHECK (singleton_id=1),
    naming_order TEXT NOT NULL CHECK (naming_order IN ('keep','first','last'))
);

# Ledgerleaf

Ledgerleaf is a command-line budgeting tool that keeps everything in one plain-text file you can read, edit and put under version control. It follows the envelope method: every unit of income is assigned to a named envelope before it is spent.

## Example

    ledgerleaf add 2024-05-02 "Corner grocer" -42.10 --envelope food
    ledgerleaf fund food 300
    ledgerleaf report --month 2024-05

The report shows, per envelope, what was funded, what was spent and what is left. An envelope that goes negative is printed in red and listed again at the bottom under "to cover".

## The file format

One transaction per line, tab-separated: date, payee, amount, envelope, optional note. Lines starting with `#` are comments. Because the file is the database, a backup is a copy of one file.

## Features

- Recurring transactions with `ledgerleaf repeat` (weekly, monthly, yearly)
- CSV import with per-bank mapping files; 11 mappings ship with the tool
- A `rollover` command that carries what is left in each envelope into the next month
- Multiple currencies in one file, with a manual exchange-rate table

## Install

Ledgerleaf is written in Python and needs version 3.11 or newer:

    pipx install ledgerleaf

The current release is 1.6.1.

## Status

Maintained by one person. Bug fixes are welcome; new features are discussed in an issue first. There is no graphical interface and none is planned.

## License

BSD-3-Clause.

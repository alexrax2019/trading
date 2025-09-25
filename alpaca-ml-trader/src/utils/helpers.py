def log_message(message):
    """Logs a message to the console."""
    print(f"[LOG] {message}")

def calculate_percentage_change(old_value, new_value):
    """Calculates the percentage change between two values."""
    if old_value == 0:
        return 0
    return ((new_value - old_value) / old_value) * 100

def format_price(price):
    """Formats the price to two decimal places."""
    return f"{price:.2f}"

def validate_order_quantity(quantity):
    """Validates the order quantity."""
    if quantity <= 0:
        raise ValueError("Order quantity must be greater than zero.")
    return quantity

def parse_date(date_string):
    """Parses a date string into a datetime object."""
    from datetime import datetime
    return datetime.strptime(date_string, "%Y-%m-%d")
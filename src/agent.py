class CalendarNegotiator:
    def negotiate_time(self, available_slots: list, preference: str) -> str:
        # Mock logic
        return available_slots[0] if available_slots else "No match found"

if __name__ == "__main__":
    agent = CalendarNegotiator()
    print(agent.negotiate_time(["10:00 AM", "02:00 PM"], "morning"))

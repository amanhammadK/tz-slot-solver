#!/usr/bin/env node

interface TimeSlot {
  date: string;
  start: string;
  end: string;
  score: number;
}

function findSlots(participants: number, durationMinutes: number, days: number = 7): TimeSlot[] {
  const slots: TimeSlot[] = [];
  const now = new Date();
  for (let d = 0; d < days; d++) {
    const date = new Date(now); date.setDate(date.getDate() + d);
    if (date.getDay() === 0 || date.getDay() === 6) continue;
    for (let h = 9; h < 17; h++) {
      const score = Math.random() * participants;
      slots.push({ date: date.toISOString().split('T')[0], start: `${h}:00`, end: `${h + durationMinutes / 60}:00`, score });
    }
  }
  return slots.sort((a, b) => b.score - a.score).slice(0, 5);
}

const participants = parseInt(process.argv[2] || '3');
const duration = parseInt(process.argv[3] || '60');
const slots = findSlots(participants, duration);
console.log('Top meeting slots:');
slots.forEach(s => console.log(`  ${s.date} ${s.start}-${s.end} (score: ${s.score.toFixed(2)})`));

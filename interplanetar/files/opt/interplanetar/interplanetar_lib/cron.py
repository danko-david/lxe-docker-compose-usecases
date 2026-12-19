# Cron schedules without a cron daemon: "minute hour day month weekday" with *, */n, a-b, a-b/n
# and lists, matched against UTC time. A day and a weekday that are both restricted match when
# either does, as in cron.

import time

RANGES = [(0, 59), (0, 23), (1, 31), (1, 12), (0, 7)]
NAMES = ['minute', 'hour', 'day', 'month', 'weekday']


def _field(text, low, high, name):
	from .settings import SettingError
	values = set()
	for part in text.split(','):
		step = 1
		if '/' in part:
			part, s = part.split('/', 1)
			if not s.isdigit() or int(s) == 0:
				raise SettingError('The step "%s" of the %s field is not a number above 0' % (s, name))
			step = int(s)
		if part == '*':
			a, b = low, high
		elif '-' in part:
			a, b = part.split('-', 1)
			if not (a.isdigit() and b.isdigit()):
				raise SettingError('"%s" of the %s field is not a range of numbers' % (part, name))
			a, b = int(a), int(b)
		elif part.isdigit():
			a = b = int(part)
			if step != 1:
				b = high
		else:
			raise SettingError('"%s" of the %s field is not a number, a range or *' % (part, name))
		if a < low or b > high or a > b:
			raise SettingError('"%s" of the %s field is outside %d-%d' % (part, name, low, high))
		values.update(range(a, b + 1, step))
	return values


def parse(spec):
	from .settings import SettingError
	parts = spec.split()
	if len(parts) != 5:
		raise SettingError('"%s" is not a cron schedule: five fields, minute hour day month weekday' % spec)
	sets = [_field(p, low, high, n) for p, (low, high), n in zip(parts, RANGES, NAMES)]
	if 7 in sets[4]:
		sets[4].add(0)
	day_any = parts[2] == '*'
	weekday_any = parts[4] == '*'

	def match(t):
		tm = time.gmtime(t)
		if tm.tm_min not in sets[0] or tm.tm_hour not in sets[1] or tm.tm_mon not in sets[3]:
			return False
		day = tm.tm_mday in sets[2]
		weekday = (tm.tm_wday + 1) % 7 in sets[4]
		if day_any or weekday_any:
			return day and weekday
		return day or weekday
	return match

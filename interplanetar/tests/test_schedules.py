import calendar
import unittest

import common  # noqa: F401
from interplanetar_lib import cron, features
from interplanetar_lib.settings import SettingError


def at(text):
	return calendar.timegm(__import__('time').strptime(text, '%Y-%m-%d %H:%M'))


class Cron(unittest.TestCase):
	def test_every_minute_matches_every_minute(self):
		self.assertTrue(cron.parse('* * * * *')(at('2026-12-18 13:37')))

	def test_a_minute_of_every_hour(self):
		m = cron.parse('10 * * * *')
		self.assertTrue(m(at('2026-12-18 13:10')))
		self.assertFalse(m(at('2026-12-18 13:11')))

	def test_steps_ranges_and_lists(self):
		m = cron.parse('*/15 8-17 * * 1-5')
		self.assertTrue(m(at('2026-12-18 08:45')))  # a Friday
		self.assertFalse(m(at('2026-12-19 08:45')))  # Saturday
		self.assertFalse(m(at('2026-12-18 18:00')))
		self.assertTrue(cron.parse('0 0 1,15 * *')(at('2026-12-15 00:00')))

	def test_day_or_weekday_when_both_are_given(self):
		m = cron.parse('0 0 1 * 0')
		self.assertTrue(m(at('2026-12-01 00:00')))  # the 1st, a Tuesday
		self.assertTrue(m(at('2026-12-20 00:00')))  # a Sunday

	def test_a_schedule_with_four_fields_is_refused(self):
		with self.assertRaisesRegex(SettingError, 'five fields'):
			cron.parse('* * * *')

	def test_a_minute_out_of_range_is_refused(self):
		with self.assertRaisesRegex(SettingError, 'outside 0-59'):
			cron.parse('60 * * * *')


class Retention(unittest.TestCase):
	def test_keeps_the_newest_count(self):
		slots = [('a', 1), ('b', 1), ('c', 1), ('d', 1)]
		self.assertEqual(features.keep_slots(slots, keep_count=3), ['a'])

	def test_keeps_the_newest_up_to_a_size_counting_each_version_whole(self):
		slots = [('a', 200), ('b', 200), ('c', 200), ('d', 200)]
		self.assertEqual(features.keep_slots(slots, keep_size=500), ['a', 'b'])

	def test_the_newest_version_stays_even_when_larger_than_the_size(self):
		self.assertEqual(features.keep_slots([('a', 10), ('b', 1000)], keep_size=500), ['a'])


class Ticker(unittest.TestCase):
	def test_a_job_does_not_run_twice_at_the_same_time(self):
		import threading
		t = features.Ticker()
		release = threading.Event()
		self.assertTrue(t.due('job', 0, release.wait))
		self.assertFalse(t.due('job', 0, release.wait))
		release.set()

	def test_a_job_waits_its_first_delay(self):
		t = features.Ticker()
		self.assertFalse(t.due('gc', 3600, lambda: None, first_delay=3600))


if __name__ == '__main__':
	unittest.main()

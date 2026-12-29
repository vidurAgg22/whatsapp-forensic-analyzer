import json

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase

from analyzer.models import ChatSession
from analyzer.services import parse_chat

CHAT = '\n'.join(f'02/06/25, 7:0{i} pm - {"Asha" if i % 2 else "Rohan"}: message {i}' for i in range(8))


def upload(client, text=CHAT, name='family.txt'):
    response = client.post('/', {'chat_file': SimpleUploadedFile(name, text.encode())})
    return int(response.url.strip('/').split('/')[-1])


class ParserTests(TestCase):
    def test_24_hour_times(self):
        android = '\n'.join(f'02/06/25, 1{i}:03 - Asha: hi {i}' for i in range(6))
        iphone = '\n'.join(f'[15/01/24, 1{i}:14:59] Asha: hi {i}' for i in range(6))
        for text in (android, iphone):
            parsed = parse_chat(text)
            self.assertEqual(parsed['total_messages'], 6)
            self.assertEqual(parsed['messages'][5]['hour'], 15)

    def test_ordinary_messages_are_kept(self):
        for text in ('I left the office', 'he removed the file', 'she added salt', 'only 2 days left'):
            self.assertEqual(parse_chat(f'02/06/25, 7:03 pm - Asha: {text}')['total_messages'], 1, text)

    def test_system_messages_are_dropped(self):
        for text in ('This message was deleted', 'You deleted this message', 'Missed voice call'):
            self.assertEqual(parse_chat(f'02/06/25, 7:03 pm - Asha: {text}')['total_messages'], 0, text)
        for text in ('Rohan added you', 'Asha left', 'Rohan removed Asha'):
            self.assertEqual(parse_chat(f'[15/01/24, 6:14:59 PM] Group: \u200e{text}')['total_messages'], 0, text)


class PrivacyTests(TestCase):
    def test_upload_is_private_to_its_browser(self):
        owner, stranger = Client(), Client()
        chat = upload(owner)
        for page in ('dashboard', 'forensics', 'search'):
            self.assertEqual(owner.get(f'/{page}/{chat}/').status_code, 200, page)
            self.assertEqual(stranger.get(f'/{page}/{chat}/').status_code, 404, page)
        for page in ('/', '/sessions/'):
            self.assertContains(owner.get(page), f'/dashboard/{chat}/')
            self.assertNotContains(stranger.get(page), f'/dashboard/{chat}/')
        self.assertEqual(stranger.post(f'/delete/{chat}/').status_code, 404)
        self.assertTrue(ChatSession.objects.filter(id=chat).exists())
        owner.post(f'/delete/{chat}/')
        self.assertFalse(ChatSession.objects.filter(id=chat).exists())

    def test_samples_are_shared_and_stored_once(self):
        first, second = Client(), Client()
        url = first.post('/', {'sample_id': 'suspicious'}).url
        self.assertEqual(second.post('/', {'sample_id': 'suspicious'}).url, url)
        self.assertEqual(second.get(url).status_code, 200)
        second.post(url.replace('dashboard', 'delete'))
        self.assertEqual(ChatSession.objects.count(), 1)

    def test_debug_page_is_gone(self):
        self.assertEqual(self.client.get('/debug/1/').status_code, 404)


class PageTests(TestCase):
    def test_bad_search_date_does_not_crash(self):
        chat = upload(self.client)
        for date in ('abc', '2025-99-99'):
            self.assertEqual(self.client.get(f'/search/{chat}/', {'date': date}).status_code, 200)
        self.assertEqual(json.loads(self.client.get(f'/search/{chat}/', {'date': '2025-06-02'}).content)['count'], 8)

    def test_script_tag_in_a_name_is_escaped(self):
        chat = upload(self.client, CHAT.replace('Asha', '</script><script>alert(1)</script>'))
        for page in ('dashboard', 'forensics'):
            self.assertNotContains(self.client.get(f'/{page}/{chat}/'), '<script>alert(1)')

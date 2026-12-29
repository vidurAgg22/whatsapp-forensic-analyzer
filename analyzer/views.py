import json
import logging
import os
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib import messages
from django.core.cache import cache
from django.http import Http404, JsonResponse
from django.utils.dateparse import parse_date
from django.conf import settings
from analyzer.models import ChatSession, Message
from analyzer.services import parse_chat, save_chat_to_db, get_analysis
from analyzer.services.forensics import get_forensics

logger = logging.getLogger(__name__)


FEATURES = [
    'EDA Dashboard', 'Sentiment Analysis', 'Keyword Detection',
    'Knowledge Graph', 'Word Cloud', 'Link Extraction',
    'Emoji Analysis', 'Activity Heatmap',
]

SAMPLE_CHATS = [
    {
        'id'         : 'college',
        'name'       : '🎓 College Study Group',
        'description': 'Android format · 5 members · Casual Hindi+English · 250+ messages',
        'file'       : 'sample_college_group_android.txt',
        'color'      : 'green',
    },
    {
        'id'         : 'business',
        'name'       : '💼 Business Team',
        'description': 'iPhone format · 5 members · Professional English · Links & docs shared',
        'file'       : 'sample_business_group_iphone.txt',
        'color'      : 'blue',
    },
    {
        'id'         : 'suspicious',
        'name'       : '🚨 Suspicious Group (Forensics Demo)',
        'description': 'Android format · 4 members · Criminal keywords · Best for forensics report',
        'file'       : 'sample_suspicious_group_android.txt',
        'color'      : 'red',
    },
    {
    'id'         : 'coders',
    'name'       : '💻 Coders Group (Real Dataset)',
    'description': 'Android format · 130 members · 10,400+ messages · Used in published research paper',
    'file'       : 'edited_chats.txt',
    'color'      : 'purple',
    },
]


def to_js(data):
    """JSON that is safe inside a <script> tag, even if a chat contains '</script>'."""
    return json.dumps(data).replace('<', '\\u003c').replace('>', '\\u003e').replace('&', '\\u0026')


def own_chat_ids(request):
    return request.session.get('chat_ids', [])


def get_chat_or_404(request, session_id):
    """Uploaded chats are private: only the browser that uploaded one can open it."""
    session = get_object_or_404(ChatSession, id=session_id)
    if not session.is_sample and session.id not in own_chat_ids(request):
        raise Http404('Chat not found')
    return session


def home(request):
    if request.method == 'POST':
        sample_id = request.POST.get('sample_id')
        if sample_id:
            return load_sample(request, sample_id)

        chat_file = request.FILES.get('chat_file')
        if not chat_file:
            messages.error(request, 'Please select a file to upload.')
            return redirect('home')
        if not chat_file.name.endswith('.txt'):
            messages.error(request, 'Please upload a .txt file exported from WhatsApp.')
            return redirect('home')
        if chat_file.size > 10 * 1024 * 1024:
            messages.error(request, 'File too large. Maximum size is 10MB.')
            return redirect('home')

        try:
            raw_content  = chat_file.read().decode('utf-8', errors='ignore')
            parsed       = parse_chat(raw_content)
            if parsed['total_messages'] == 0:
                messages.error(request, 'No messages found. Make sure this is a valid WhatsApp export.')
                return redirect('home')
            session_name = chat_file.name.replace('.txt', '')
            session      = save_chat_to_db(parsed, session_name)
            request.session['chat_ids'] = own_chat_ids(request) + [session.id]
            return redirect('dashboard', session_id=session.id)
        except Exception:
            messages.error(request, 'Something went wrong processing the file. Please try again.')
            return redirect('home')

    recent_sessions = ChatSession.objects.filter(id__in=own_chat_ids(request)).order_by('-uploaded_at')[:5]
    return render(request, 'analyzer/home.html', {
        'recent_sessions': recent_sessions,
        'features'       : FEATURES,
        'sample_chats'   : SAMPLE_CHATS,
    })


def load_sample(request, sample_id):
    sample = next((s for s in SAMPLE_CHATS if s['id'] == sample_id), None)
    if not sample:
        messages.error(request, 'Sample not found.')
        return redirect('home')
    # Reuse the saved copy instead of storing the whole sample again on every click
    saved = ChatSession.objects.filter(is_sample=True, session_name=sample['name']).first()
    if saved:
        return redirect('dashboard', session_id=saved.id)
    try:
        sample_path = os.path.join(
            settings.BASE_DIR, 'analyzer', 'sample_chats', sample['file']
        )
        with open(sample_path, 'r', encoding='utf-8') as f:
            raw_content = f.read()
        parsed  = parse_chat(raw_content)
        session = save_chat_to_db(parsed, sample['name'], is_sample=True)
        return redirect('dashboard', session_id=session.id)
    except FileNotFoundError:
        messages.error(request, 'Sample file not found on server.')
        return redirect('home')
    except Exception:
        messages.error(request, 'Could not load sample. Please try again.')
        return redirect('home')


def dashboard(request, session_id):
    session  = get_chat_or_404(request, session_id)
    # A saved chat never changes, so large chats are only analysed once an hour
    analysis = cache.get_or_set(f'analysis:{session.id}', lambda: get_analysis(session), 3600)

    chart_data = {}
    if analysis.get('has_enough_data'):
        chart_data = {
            'top_members'          : to_js(list(analysis['top_members'])),
            'avg_length_data'      : to_js(analysis['avg_length_data']),
            'msgs_per_day'         : to_js(analysis['msgs_per_day']),
            'msgs_by_hour'         : to_js(analysis['msgs_by_hour']),
            'msgs_by_day'          : to_js(analysis['msgs_by_day']),
            'msgs_by_month'        : to_js(analysis['msgs_by_month']),
            'top_words'            : to_js(analysis['top_words']),
            'top_media'            : to_js(list(analysis.get('top_media', []))),
            'sentiment'            : to_js(analysis.get('sentiment', {})),
            'member_sentiment_list': to_js(analysis['sentiment'].get('member_sentiment_list', [])),
            'heatmap_months'       : to_js(analysis['heatmap_months']),
            'heatmap_days'         : to_js(analysis['heatmap_days']),
            'heatmap_z'            : to_js(analysis['heatmap_z']),
            'top_emojis'           : to_js(analysis['top_emojis']),
        }

    return render(request, 'analyzer/dashboard.html', {
        'session'   : session,
        'analysis'  : analysis,
        'chart_data': chart_data,
    })


def forensics(request, session_id):
    session        = get_chat_or_404(request, session_id)
    forensics_data = get_forensics(session)

    # Get all unique senders for the dropdown
    senders = list(
        Message.objects.filter(session=session, is_system=False)
        .values_list('sender', flat=True)
        .distinct()
        .order_by('sender')
    )

    # Get all unique dates that have messages for the date picker
    from django.db.models.functions import TruncDate
    from django.db.models import Count
    active_dates = list(
        Message.objects.filter(session=session, is_system=False)
        .annotate(date=TruncDate('timestamp'))
        .values_list('date', flat=True)
        .distinct()
        .order_by('date')
    )
    # Format as strings for JS
    active_dates_str = [str(d) for d in active_dates]

    return render(request, 'analyzer/forensics.html', {
        'session'           : session,
        'data'              : forensics_data,
        'senders'           : senders,
        'active_dates'      : to_js(active_dates_str),
        'graph_data'        : to_js(forensics_data['graph_data']),
    })


def search_messages(request, session_id):
    """AJAX endpoint — search messages in a session."""
    session = get_chat_or_404(request, session_id)
    query   = request.GET.get('q', '').strip()
    try:
        date = parse_date(request.GET.get('date', '').strip())
    except ValueError:
        date = None
    sender  = request.GET.get('sender', '').strip()

    msgs = Message.objects.filter(
        session=session,
        is_system=False,
        is_media=False,
    ).order_by('timestamp')

    if query:
        msgs = msgs.filter(content__icontains=query)
    if date:
        msgs = msgs.filter(timestamp__date=date)
    if sender:
        msgs = msgs.filter(sender__exact=sender)

    results = []
    for msg in msgs[:100]:
        results.append({
            'sender'   : msg.sender,
            'content'  : msg.content,
            'timestamp': msg.timestamp.strftime('%d %b %Y, %I:%M %p'),
            'date'     : msg.timestamp.strftime('%Y-%m-%d'),
            'hour'     : msg.hour,
        })

    return JsonResponse({'results': results, 'count': len(results)})


def translate_message(request):
    """AJAX endpoint — translate a message using deep-translator."""
    if request.method != 'POST':
        return JsonResponse({'error': 'POST required'}, status=405)

    try:
        body        = json.loads(request.body)
        text        = body.get('text', '').strip()
        target_lang = body.get('target_lang', 'en')

        if not text:
            return JsonResponse({'error': 'No text provided'}, status=400)

        from deep_translator import GoogleTranslator
        translated = GoogleTranslator(source='auto', target=target_lang).translate(text)
        return JsonResponse({'translated': translated})

    except Exception:
        logger.exception('Translation failed')
        return JsonResponse({'error': 'Translation is not available right now.'}, status=502)


def delete_session(request, session_id):
    session = get_chat_or_404(request, session_id)
    if request.method == 'POST' and not session.is_sample:
        session.delete()
        messages.success(request, 'Session deleted.')
    return redirect('home')


def all_sessions(request):
    sessions = ChatSession.objects.filter(id__in=own_chat_ids(request)).order_by('-uploaded_at')
    return render(request, 'analyzer/sessions.html', {'sessions': sessions})


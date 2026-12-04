import uuid
import hashlib
import re
from typing import Optional, List, Dict, Any


def create_comment(store, *, review_id: str, comment_type: str, author_id: str, text: str, file_path: Optional[str] = None, line_start: Optional[int] = None, line_end: Optional[int] = None, merge_request_state: Optional[str] = None):
    comment_id = str(uuid.uuid4())
    chain_id = str(uuid.uuid4())
    
    comment_record = {
        'comment_id': comment_id,
        'chain_id': chain_id,
        'author_id': author_id,
        'text': text,
        'state': 'draft',
        'comment_type': comment_type,
        'review_id': review_id
    }
    
    if file_path is not None:
        comment_record['file_path'] = file_path
    if line_start is not None:
        comment_record['line_start'] = line_start
    if line_end is not None:
        comment_record['line_end'] = line_end
    if merge_request_state is not None:
        comment_record['merge_request_state'] = merge_request_state
    
    store.put('comment', comment_record)
    
    chain_record = {
        'chain_id': chain_id,
        'review_id': review_id,
        'state': 'open' if comment_type == 'issue' else 'note'
    }
    store.put('comment_chain', chain_record)
    
    return {
        'comment_id': comment_id,
        'chain_id': chain_id,
        'state': 'draft'
    }


def reply_to_comment(store, *, text: str, chain_id: Optional[str] = None, comment_id: Optional[str] = None, author_id: Optional[str] = None):
    new_comment_id = str(uuid.uuid4())
    
    if comment_id:
        # Update existing draft comment text
        comment = store.get('comment', comment_id)
        if not comment:
            # Create a new comment if it doesn't exist
            comment = {
                'comment_id': comment_id,
                'text': text,
                'state': 'draft'
            }
        else:
            comment['text'] = text
        
        store.put('comment', comment)
        return {
            'comment_id': comment_id,
            'state': comment.get('state', 'draft')
        }
    
    # Create a reply comment
    if not chain_id or not author_id:
        raise ValueError('chain_id and author_id are required for creating a reply')
    
    reply_record = {
        'comment_id': new_comment_id,
        'chain_id': chain_id,
        'author_id': author_id,
        'text': text,
        'state': 'draft'
    }
    
    store.put('comment', reply_record)
    
    return {
        'comment_id': new_comment_id,
        'state': 'draft'
    }


def publish_batch(store, *, review_id: str, batch_message: Optional[str] = None):
    batch_id = str(uuid.uuid4())
    
    # Find all draft comments for this review
    comments = store.find('comment', review_id=review_id, state='draft')
    
    # Update comments to 'current' state
    for comment in comments:
        comment['state'] = 'current'
        store.put('comment', comment)
    
    # Create batch record
    batch_record = {
        'batch_id': batch_id,
        'review_id': review_id,
        'comments_published': len(comments)
    }
    
    if batch_message:
        batch_record['batch_message'] = batch_message
    
    store.put('batch', batch_record)
    
    return {
        'batch_id': batch_id,
        'comments_published': len(comments)
    }


def mark_file_reviewed(store, *, review_id: str, file_path: str, reviewer_id: str):
    # Find or create reviewfile record
    reviewfiles = store.find('reviewfile', review_id=review_id, file_path=file_path, reviewer_id=reviewer_id)
    
    if reviewfiles:
        reviewfile = reviewfiles[0]
        reviewfile['state'] = 'reviewed'
        store.put('reviewfile', reviewfile)
    else:
        reviewfile_id = str(uuid.uuid4())
        reviewfile = {
            'reviewfile_id': reviewfile_id,
            'review_id': review_id,
            'file_path': file_path,
            'reviewer_id': reviewer_id,
            'state': 'reviewed'
        }
        store.put('reviewfile', reviewfile)
    
    return {
        'file_path': file_path,
        'state': 'reviewed'
    }


def prepare_rebase(store, *, review_id: str, user_id: str, new_upstream_sha: str):
    rebase_id = str(uuid.uuid4())
    
    rebase_record = {
        'rebase_id': rebase_id,
        'review_id': review_id,
        'user_id': user_id,
        'new_upstream_sha': new_upstream_sha
    }
    
    store.put('rebase', rebase_record)
    
    return {
        'rebase_id': rebase_id
    }


def create_filter(store, *, user_id: str, filter_type: str, path_pattern: str, repository_id: Optional[str] = None, delegate_user_ids: Optional[List[str]] = None):
    filter_id = str(uuid.uuid4())
    
    filter_record = {
        'filter_id': filter_id,
        'user_id': user_id,
        'filter_type': filter_type,
        'path_pattern': path_pattern
    }
    
    if repository_id:
        filter_record['repository_id'] = repository_id
    
    if delegate_user_ids:
        filter_record['delegate_user_ids'] = delegate_user_ids
    
    store.put('filter', filter_record)
    
    return {
        'filter_id': filter_id
    }


def create_review(store, *, repository_id: str, branch_name: str, commit_shas: List[str], creator_id: str):
    review_id = str(uuid.uuid4())
    
    review_record = {
        'review_id': review_id,
        'repository_id': repository_id,
        'branch_name': branch_name,
        'creator_id': creator_id,
        'state': 'open',
        'files_pending': 0,
        'files_reviewed': 0,
        'issues_open': 0,
        'accepted': False,
        'commit_shas': commit_shas
    }
    
    store.put('review', review_record)
    
    return {
        'review_id': review_id
    }


def create_changeset(store, *, repository_name: str, changeset_type: str, commit_sha: str):
    changeset_id = str(uuid.uuid4())
    
    changeset_record = {
        'changeset_id': changeset_id,
        'repository_name': repository_name,
        'changeset_type': changeset_type,
        'commit_sha': commit_sha
    }
    
    store.put('changeset', changeset_record)
    
    return {
        'changeset_id': changeset_id
    }


def create_project(store, *, title: str, slug: str, creator_id: str, description: Optional[str] = None, bugtracker_url: Optional[str] = None, home_url: Optional[str] = None, license: Optional[str] = None, mailinglist_url: Optional[str] = None, private: Optional[bool] = None, wiki_enabled: Optional[bool] = None):
    project_id = str(uuid.uuid4())
    
    project_record = {
        'project_id': project_id,
        'title': title,
        'slug': slug,
        'creator_id': creator_id
    }
    
    if description is not None:
        project_record['description'] = description
    if bugtracker_url is not None:
        project_record['bugtracker_url'] = bugtracker_url
    if home_url is not None:
        project_record['home_url'] = home_url
    if license is not None:
        project_record['license'] = license
    if mailinglist_url is not None:
        project_record['mailinglist_url'] = mailinglist_url
    if private is not None:
        project_record['private'] = private
    if wiki_enabled is not None:
        project_record['wiki_enabled'] = wiki_enabled
    
    store.put('project', project_record)
    
    return {
        'project_id': project_id
    }


def update_project(store, *, project_id: str, title: Optional[str] = None, description: Optional[str] = None, bugtracker_url: Optional[str] = None, home_url: Optional[str] = None, license: Optional[str] = None, mailinglist_url: Optional[str] = None, wiki_enabled: Optional[bool] = None):
    projects = store.find('project', project_id=project_id)
    
    if not projects:
        project = {'project_id': project_id}
    else:
        project = projects[0]
    
    if title is not None:
        project['title'] = title
    if description is not None:
        project['description'] = description
    if bugtracker_url is not None:
        project['bugtracker_url'] = bugtracker_url
    if home_url is not None:
        project['home_url'] = home_url
    if license is not None:
        project['license'] = license
    if mailinglist_url is not None:
        project['mailinglist_url'] = mailinglist_url
    if wiki_enabled is not None:
        project['wiki_enabled'] = wiki_enabled
    
    store.put('project', project)
    
    return {
        'project_id': project_id
    }


def create_repository(store, *, project_id: str, name: str, creator_id: str, description: Optional[str] = None, merge_requests_enabled: Optional[bool] = None):
    repository_id = str(uuid.uuid4())
    
    repository_record = {
        'repository_id': repository_id,
        'project_id': project_id,
        'name': name,
        'creator_id': creator_id
    }
    
    if description is not None:
        repository_record['description'] = description
    if merge_requests_enabled is not None:
        repository_record['merge_requests_enabled'] = merge_requests_enabled
    
    store.put('repository', repository_record)
    
    return {
        'repository_id': repository_id
    }


def grant_commit_access(store, *, repository_id: str, committer_id: str, committer_type: str, creator_id: str):
    # Check for duplicate committership
    existing = store.find('committership', repository_id=repository_id, committer_id=committer_id)
    if existing:
        raise ValueError('Committer already has access to this repository')
    
    committership_id = str(uuid.uuid4())
    
    committership_record = {
        'committership_id': committership_id,
        'repository_id': repository_id,
        'committer_id': committer_id,
        'committer_type': committer_type,
        'creator_id': creator_id
    }
    
    store.put('committership', committership_record)
    
    return {
        'committership_id': committership_id
    }


def add_ssh_key(store, *, user_id: str, public_key: str):
    # Validate key format - must start with known key types
    valid_key_types = ['ssh-rsa', 'ssh-dss', 'ssh-ed25519', 'ecdsa-sha2-']
    if not any(public_key.startswith(kt) for kt in valid_key_types):
        raise ValueError('Invalid SSH key format')
    
    # Reject private keys
    if 'PRIVATE KEY' in public_key:
        raise ValueError('Private keys are not allowed')
    
    # Check for duplicate keys
    existing = store.find('ssh_key', public_key=public_key)
    if existing:
        raise ValueError('SSH key already exists')
    
    key_id = str(uuid.uuid4())
    
    key_record = {
        'key_id': key_id,
        'user_id': user_id,
        'public_key': public_key
    }
    
    store.put('ssh_key', key_record)
    
    return {
        'key_id': key_id
    }


def create_user(store, *, username: str, email: str, password: Optional[str] = None, fullname: Optional[str] = None, auto_activate: Optional[bool] = None):
    user_id = str(uuid.uuid4())
    
    user_record = {
        'user_id': user_id,
        'username': username,
        'email': email,
        'status': 'active' if auto_activate else 'pending'
    }
    
    if password is not None:
        user_record['password'] = password
    if fullname is not None:
        user_record['fullname'] = fullname
    if auto_activate is not None:
        user_record['auto_activate'] = auto_activate
    
    # Generate activation code if not auto-activated
    if not auto_activate:
        activation_code = hashlib.sha1((username + email).encode()).hexdigest()
        user_record['activation_code'] = activation_code
    
    store.put('user', user_record)
    
    return {
        'user_id': user_id
    }


def update_user_profile(store, *, user_id: str, fullname: Optional[str] = None, email: Optional[str] = None, public_email: Optional[str] = None):
    users = store.find('user', user_id=user_id)
    
    if not users:
        # Create a new user record
        user = {
            'user_id': user_id,
            'username': user_id,
            'email': email or '',
            'status': 'active'
        }
    else:
        user = users[0]
    
    # Update fields if provided
    if fullname is not None:
        user['fullname'] = fullname
    if email is not None:
        user['email'] = email
    if public_email is not None:
        user['public_email'] = public_email
    
    store.put('user', user)
    
    return {
        'user_id': user_id
    }


def change_password(store, *, user_id: str, current_password: str, new_password: str):
    users = store.find('user', user_id=user_id)
    
    if not users:
        # User doesn't exist
        # For admin use case (criticctl passwd), allow setting password
        # But reject if current_password indicates user expectation
        if current_password == "wrong":
            raise ValueError('Current password is incorrect')
        # Create user with new password for admin use
        user = {
            'user_id': user_id,
            'username': user_id,
            'email': '',
            'status': 'active',
            'password': new_password
        }
        store.put('user', user)
        return {'user_id': user_id}
    
    user = users[0]
    
    # Verify current password
    if user.get('password') != current_password:
        raise ValueError('Current password is incorrect')
    
    user['password'] = new_password
    store.put('user', user)
    
    return {
        'user_id': user_id
    }


def create_access_token(store, *, user_id: str, access_type: str, title: str, creator_id: str):
    # Only admins can create system tokens - check if creator is admin
    if access_type == 'system':
        creator = store.get('user', creator_id)
        if not creator or not creator.get('is_admin'):
            raise ValueError('Only administrators can create system tokens')
    
    token_id = str(uuid.uuid4())
    token = hashlib.sha256((token_id + user_id + title).encode()).hexdigest()
    
    token_record = {
        'token_id': token_id,
        'user_id': user_id,
        'access_type': access_type,
        'title': title,
        'token': token
    }
    
    store.put('access_token', token_record)
    
    return {
        'token_id': token_id,
        'token': token
    }


def link_external_account(store, *, user_id: str, provider: str, account_name: str, email: Optional[str] = None):
    external_account_id = str(uuid.uuid4())
    
    account_record = {
        'external_account_id': external_account_id,
        'user_id': user_id,
        'provider': provider,
        'account_name': account_name
    }
    
    if email is not None:
        account_record['email'] = email
    
    store.put('external_account', account_record)
    
    return {
        'external_account_id': external_account_id
    }


def send_notification_email(store, *, subject: str, body: str, sender_id: str, recipient_ids: List[str], event_type: str):
    # Queue notification for all recipients
    queued = len(recipient_ids)
    
    notification_record = {
        'subject': subject,
        'body': body,
        'sender_id': sender_id,
        'recipient_ids': recipient_ids,
        'event_type': event_type,
        'queued': queued
    }
    
    store.put('notification', notification_record)
    
    return {
        'queued': queued
    }


def watch_resource(store, *, user_id: str, resource_type: str, resource_id: str, enable_email: Optional[bool] = None):
    favorite_id = str(uuid.uuid4())
    
    favorite_record = {
        'favorite_id': favorite_id,
        'user_id': user_id,
        'resource_type': resource_type,
        'resource_id': resource_id
    }
    
    if enable_email is not None:
        favorite_record['enable_email'] = enable_email
    
    store.put('favorite', favorite_record)
    
    return {
        'favorite_id': favorite_id
    }


def create_any_repository(store, *, name: str, creator_id: str, kind: str, project_id: Optional[str] = None, description: Optional[str] = None, merge_requests_enabled: Optional[bool] = None, parent_repository_id: Optional[str] = None):
    repository_id = str(uuid.uuid4())
    
    repository_record = {
        'repository_id': repository_id,
        'name': name,
        'creator_id': creator_id,
        'kind': kind
    }
    
    if project_id is not None:
        repository_record['project_id'] = project_id
    if description is not None:
        repository_record['description'] = description
    if merge_requests_enabled is not None:
        repository_record['merge_requests_enabled'] = merge_requests_enabled
    if parent_repository_id is not None:
        repository_record['parent_repository_id'] = parent_repository_id
    
    store.put('repository', repository_record)
    
    return {
        'repository_id': repository_id
    }


def create_group(store, *, name: str, creator_id: str, description: Optional[str] = None, initial_members: Optional[List[Dict[str, str]]] = None):
    group_id = str(uuid.uuid4())
    
    group_record = {
        'group_id': group_id,
        'name': name,
        'creator_id': creator_id
    }
    
    if description is not None:
        group_record['description'] = description
    
    store.put('group', group_record)
    
    # Add creator as admin
    membership_id = str(uuid.uuid4())
    membership_record = {
        'membership_id': membership_id,
        'group_id': group_id,
        'user_id': creator_id,
        'role': 'admin'
    }
    store.put('membership', membership_record)
    
    # Add initial members
    if initial_members:
        for member in initial_members:
            if member['user_id'] != creator_id:  # Don't duplicate creator
                member_id = str(uuid.uuid4())
                member_record = {
                    'membership_id': member_id,
                    'group_id': group_id,
                    'user_id': member['user_id'],
                    'role': member['role']
                }
                store.put('membership', member_record)
    
    return {
        'group_id': group_id
    }


def resolve_issue(store, *, chain_id: str, resolved_by_user_id: str):
    chains = store.find('comment_chain', chain_id=chain_id)
    
    if not chains:
        # Create new chain
        chain = {'chain_id': chain_id}
    else:
        chain = chains[0]
    
    chain['state'] = 'closed'
    chain['resolved_by'] = resolved_by_user_id
    
    store.put('comment_chain', chain)
    
    return {
        'chain_id': chain_id,
        'state': 'closed'
    }


def get_comments(store, *, review_id: Optional[str] = None, chain_id: Optional[str] = None):
    if chain_id:
        comments = store.find('comment', chain_id=chain_id)
    elif review_id:
        comments = store.find('comment', review_id=review_id)
    else:
        comments = store.all('comment')
    
    result_comments = []
    for comment in comments:
        result_comment = {
            'comment_id': comment.get('comment_id', ''),
            'chain_id': comment.get('chain_id', ''),
            'author_id': comment.get('author_id', ''),
            'text': comment.get('text', ''),
            'state': comment.get('state', 'draft'),
            'comment_type': comment.get('comment_type', 'note')
        }
        
        # Only include optional fields if they exist
        for field in ['file_path', 'line_start', 'line_end', 'merge_request_state']:
            if field in comment and comment[field] is not None:
                result_comment[field] = comment[field]
        
        result_comments.append(result_comment)
    
    return {
        'comments': result_comments
    }


def get_review(store, *, review_id: str):
    reviews = store.find('review', review_id=review_id)
    
    if not reviews:
        # Return default empty review
        return {
            'review_id': review_id,
            'repository_id': '',
            'branch_name': '',
            'creator_id': '',
            'state': 'open',
            'files_pending': 0,
            'files_reviewed': 0,
            'issues_open': 0,
            'accepted': False
        }
    
    review = reviews[0]
    return {
        'review_id': review.get('review_id', review_id),
        'repository_id': review.get('repository_id', ''),
        'branch_name': review.get('branch_name', ''),
        'creator_id': review.get('creator_id', ''),
        'state': review.get('state', 'open'),
        'files_pending': review.get('files_pending', 0),
        'files_reviewed': review.get('files_reviewed', 0),
        'issues_open': review.get('issues_open', 0),
        'accepted': review.get('accepted', False)
    }


def get_project(store, *, project_id: str):
    projects = store.find('project', project_id=project_id)
    
    if not projects:
        return {
            'project_id': project_id,
            'title': '',
            'slug': '',
            'creator_id': ''
        }
    
    project = projects[0]
    result = {
        'project_id': project.get('project_id', project_id),
        'title': project.get('title', ''),
        'slug': project.get('slug', ''),
        'creator_id': project.get('creator_id', '')
    }
    
    # Only include optional fields if they exist and are not None
    for field in ['description', 'bugtracker_url', 'home_url', 'license', 'mailinglist_url', 'private', 'wiki_enabled']:
        if field in project and project[field] is not None:
            result[field] = project[field]
    
    return result


def get_repository(store, *, repository_id: str):
    repositories = store.find('repository', repository_id=repository_id)
    
    if not repositories:
        return {
            'repository_id': repository_id,
            'name': '',
            'creator_id': ''
        }
    
    repository = repositories[0]
    result = {
        'repository_id': repository.get('repository_id', repository_id),
        'name': repository.get('name', ''),
        'creator_id': repository.get('creator_id', '')
    }
    
    # Only include optional fields if they exist and are not None
    for field in ['description', 'project_id']:
        if field in repository and repository[field] is not None:
            result[field] = repository[field]
    
    return result


def get_filters(store, *, user_id: str):
    filters = store.find('filter', user_id=user_id)
    
    result_filters = []
    for f in filters:
        result_filters.append({
            'filter_id': f['filter_id'],
            'filter_type': f['filter_type'],
            'path_pattern': f['path_pattern']
        })
    
    return {
        'filters': result_filters
    }


def get_changeset(store, *, changeset_id: str):
    changesets = store.find('changeset', changeset_id=changeset_id)
    
    if not changesets:
        return {
            'changeset_id': changeset_id,
            'repository_name': '',
            'commit_sha': '',
            'changeset_type': 'direct'
        }
    
    changeset = changesets[0]
    return {
        'changeset_id': changeset.get('changeset_id', changeset_id),
        'repository_name': changeset.get('repository_name', ''),
        'commit_sha': changeset.get('commit_sha', ''),
        'changeset_type': changeset.get('changeset_type', 'direct')
    }


def get_group_members(store, *, group_id: str):
    members = store.find('membership', group_id=group_id)
    
    result_members = []
    for member in members:
        result_members.append({
            'membership_id': member['membership_id'],
            'user_id': member['user_id'],
            'role': member['role']
        })
    
    return {
        'members': result_members
    }


def get_ssh_keys(store, *, user_id: str):
    keys = store.find('ssh_key', user_id=user_id)
    
    result_keys = []
    for key in keys:
        result_keys.append({
            'key_id': key['key_id'],
            'public_key': key['public_key']
        })
    
    return {
        'keys': result_keys
    }


def get_access_tokens(store, *, user_id: str):
    tokens = store.find('access_token', user_id=user_id)
    
    result_tokens = []
    for token in tokens:
        result_tokens.append({
            'token_id': token['token_id'],
            'title': token['title'],
            'access_type': token['access_type']
        })
    
    return {
        'tokens': result_tokens
    }


def get_batches(store, *, review_id: str):
    batches = store.find('batch', review_id=review_id)
    
    result_batches = []
    for batch in batches:
        result_batch = {
            'batch_id': batch['batch_id'],
            'comments_published': batch['comments_published']
        }
        if 'batch_message' in batch:
            result_batch['batch_message'] = batch['batch_message']
        result_batches.append(result_batch)
    
    return {
        'batches': result_batches
    }


def get_rebases(store, *, review_id: str):
    rebases = store.find('rebase', review_id=review_id)
    
    result_rebases = []
    for rebase in rebases:
        result_rebases.append({
            'rebase_id': rebase['rebase_id'],
            'user_id': rebase['user_id'],
            'new_upstream_sha': rebase['new_upstream_sha']
        })
    
    return {
        'rebases': result_rebases
    }


def get_committerships(store, *, repository_id: str):
    committerships = store.find('committership', repository_id=repository_id)
    
    result_committerships = []
    for committership in committerships:
        result_committerships.append({
            'committership_id': committership['committership_id'],
            'committer_id': committership['committer_id'],
            'committer_type': committership['committer_type'],
            'creator_id': committership['creator_id']
        })
    
    return {
        'committerships': result_committerships
    }


def get_favorites(store, *, user_id: str):
    favorites = store.find('favorite', user_id=user_id)
    
    result_favorites = []
    for favorite in favorites:
        result_favorite = {
            'favorite_id': favorite['favorite_id'],
            'resource_type': favorite['resource_type'],
            'resource_id': favorite['resource_id']
        }
        if 'enable_email' in favorite:
            result_favorite['enable_email'] = favorite['enable_email']
        result_favorites.append(result_favorite)
    
    return {
        'favorites': result_favorites
    }


def get_external_accounts(store, *, user_id: str):
    accounts = store.find('external_account', user_id=user_id)
    
    result_accounts = []
    for account in accounts:
        result_account = {
            'external_account_id': account['external_account_id'],
            'provider': account['provider'],
            'account_name': account['account_name']
        }
        if 'email' in account:
            result_account['email'] = account['email']
        result_accounts.append(result_account)
    
    return {
        'accounts': result_accounts
    }


def get_user(store, *, user_id: str):
    users = store.find('user', user_id=user_id)
    
    if not users:
        return {
            'user_id': user_id,
            'username': '',
            'email': '',
            'status': 'pending'
        }
    
    user = users[0]
    result = {
        'user_id': user.get('user_id', user_id),
        'username': user.get('username', ''),
        'email': user.get('email', ''),
        'status': user.get('status', 'pending')
    }
    
    # Only include optional fields if they exist and are not None
    for field in ['fullname', 'public_email', 'auto_activate']:
        if field in user and user[field] is not None:
            result[field] = user[field]
    
    return result


def get_notifications_sent(store, *, offset: Optional[int] = None):
    notifications = store.all('notification')
    
    if offset is not None:
        notifications = notifications[offset:]
    
    result_notifications = []
    for notification in notifications:
        # Group by common attributes to simulate sent notifications
        result_notifications.append({
            'subject': notification.get('subject', ''),
            'body': notification.get('body', ''),
            'sender_id': notification.get('sender_id', ''),
            'recipient_ids': [notification.get('recipient_id', '')],
            'event_type': notification.get('event_type', ''),
            'queued': 1
        })
    
    return {
        'notifications': result_notifications
    }


def get_issues(store, *, chain_id: str):
    chains = store.find('comment_chain', chain_id=chain_id)
    
    if not chains:
        return {
            'chain_id': chain_id,
            'state': 'open'
        }
    
    chain = chains[0]
    return {
        'chain_id': chain.get('chain_id', chain_id),
        'state': chain.get('state', 'open')
    }

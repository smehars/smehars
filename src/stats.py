import requests
import os
import hashlib
from lxml import etree

USER_NAME = "smehars"
ACCESS_TOKEN = os.environ.get("ACCESS_TOKEN")
GRAPHQL_URL = "https://api.github.com/graphql"
HEADERS = {'Authorization': 'token ' + ACCESS_TOKEN}
OWNER_ID = None

def run_query(func_name, query, variables):
  """
  executes a query against the github graphql api
  """
  response = requests.post(
    GRAPHQL_URL,
    json={'query': query, 'variables': variables},
    headers=HEADERS
  )
  if response.status_code == 200:
    return response
  raise Exception(f'{func_name} failed with a {response.status_code}: {response.text}')

def force_close_file(data):
  """forces the file to close, preserving whatever data was written to it"""
  filename = 'cache/'+hashlib.sha256(USER_NAME.encode('utf-8')).hexdigest()+'.txt'
  with open(filename, 'w') as f:
    f.writelines(data)
  print('There was an error while writing to the cache file.', filename, 'has been updated with partial data.')

def loc_counter_one_repo(owner, repo_name, data, history, additional_total, deletion_total, commits):
  """recursively calls recusrive_loc since graphql is limited to 100 commits at a time
  only adds the LOC value of commits authored by me"""
  global OWNER_ID
  for edge in history['edges']:
    if edge['node']['author']['user'] and edge['node']['author']['user']['id'] == OWNER_ID:
      commits+=1  
      additional_total += edge['node']['additions']
      deletion_total += edge['node']['deletions']
  if history['edges'] == [] or not history['pageInfo']['hasNextPage']:
    return additional_total, deletion_total, commits
  else:
    return recursive_loc(owner, repo_name, data, additional_total, deletion_total, commits, history['pageInfo']['endCursor'])

def recursive_loc(owner, repo_name, data, additional_total=0, deletion_total=0, commits=0, cursor=None):
  """Uses  GraphQL and cursor pagination to fetch 100 commits from a repository at a time"""
  global OWNER_ID
  query = '''
  query($repo_name: String!, $owner: String!, $cursor: String){
    repository(name: $repo_name, owner: $owner){
      defaultBranchRef {
        target{ 
          ... on Commit{
            history(first: 100, after: $cursor){
              totalCount
              edges{
                node{
                  ... on Commit{
                    committedDate
                  }
                  author{
                    user{
                      id
                    }
                  }
                  deletions
                  additions
                }
              }
              pageInfo{
                endCursor
                hasNextPage
              }
            }
          }
        }
      }
    }
  }'''
  variables = {'repo_name': repo_name, 'owner': owner, 'cursor': cursor}
  response = requests.post(GRAPHQL_URL, json={'query': query, 'variables': variables}, headers=HEADERS)
  if response.status_code == 200:
    if response.json()['data']['repository']['defaultBranchRef'] is not None:
      return loc_counter_one_repo(owner, repo_name, data, response.json()['data']['repository']['defaultBranchRef']['target']['history'], additional_total, deletion_total, commits)
    else: 
      return 0, 0, 0
  force_close_file(data)
  if response.status_code == 403:
    raise Exception('too many requests')
  raise Exception(f'recursive_loc failed with a {response.status_code}: {response.text}')

def flush_cache(edges, filename):
  """wipes the cache file. called when the number of repositories changes or when the file is created for the first time"""
  with open(filename, 'w') as f:
    for node in edges:
      f.write(hashlib.sha256(node['node']['nameWithOwner'].encode('utf-8')).hexdigest() + ' 0 0 0 0\n')

def cache_builder(edges, force_cache, loc_add=0, loc_del=0):
  """checks each repository in edges to see if it has been updated since the last time it was cached
  if it has been cached, run recursive_loc on that repository to update the LOC count
  """
  filename = 'cache/' + hashlib.sha256(USER_NAME.encode('utf-8')).hexdigest() + '.txt'
  try:
    with open(filename, 'r') as f:
      data = f.readlines()
  except FileNotFoundError:
    data = []
  if len(data) != len(edges) or force_cache:
    flush_cache(edges, filename)
    with open(filename, 'r') as f:
      data = f.readlines()
  for i in range(len(edges)):
    repo_hash, commit_count, *__ = data[i].split()
    if repo_hash == hashlib.sha256(edges[i]['node']['nameWithOwner'].encode('utf-8')).hexdigest():
      try:
        if int(commit_count) != edges[i]['node']['defaultBranchRef']['target']['history']['totalCount']:
          owner, repo_name = edges[i]['node']['nameWithOwner'].split('/')
          loc = recursive_loc(owner, repo_name, data)
          data[i] = repo_hash + ' ' + str(edges[i]['node']['defaultBranchRef']['target']['history']['totalCount']) + ' ' + str(loc[2]) + ' ' + str(loc[0]) + ' ' + str(loc[1]) + '\n'
      except TypeError:
        data[i] = repo_hash + ' 0 0 0 0\n'
  with open(filename, 'w') as f:
    f.writelines(data)
  for line in data:
    loc = line.split()
    loc_add += int(loc[3])
    loc_del += int(loc[4])
  return [loc_add, loc_del, loc_add - loc_del]

def loc_query(owner_affiliation, force_cache=False, cursor=None, edges=None):
  """uses graphQL api to query all repositories I have access to
  queries 50 repositories at a time using cursor pagination
  """
  if edges is None:
    edges = []
  query = '''
  query($owner_affiliation: [RepositoryAffiliation], $login: String!, $cursor: String){
    user(login: $login){
      repositories(first: 50, after: $cursor, ownerAffiliations: $owner_affiliation){
        edges{
          node{
            ... on Repository{
              nameWithOwner
              defaultBranchRef{
                target{
                  ... on Commit{
                    history{
                      totalCount
                    }
                  }
                }
              }
            }
          }
        }
        pageInfo{
          endCursor
          hasNextPage
        }
      }
    }
  }'''
  variables = {'owner_affiliation': owner_affiliation, 'login': USER_NAME, 'cursor': cursor}
  response = run_query("loc_query", query, variables)
  data = response.json()['data']['user']['repositories']
  if data['pageInfo']['hasNextPage']:
    edges += data['edges']
    return loc_query(owner_affiliation, force_cache, data['pageInfo']['endCursor'], edges)
  else:
    return cache_builder(edges + data['edges'], force_cache)

def get_contrib_count():
  """fetches the number of repositories the user has contributed to"""
  query = '''
  query($login: String!) {
    user(login: $login) {
      repositoriesContributedTo(first: 1, contributionTypes: [COMMIT, PULL_REQUEST]) {
        totalCount
      }
    }
  }
  '''
  variables = {'login': USER_NAME}
  response = run_query("get_contrib_count", query, variables)
  return response.json()['data']['user']['repositoriesContributedTo']['totalCount']

def get_repo_count():
  """fetches the number of public repositories the user owns"""
  query = '''
  query($login: String!) {
    user(login: $login) {
      repositories(ownerAffiliations: OWNER) {
        totalCount
      }
    }
  }
  '''
  variables = {'login': USER_NAME}
  response = run_query("get_repo_count", query, variables)
  return response.json()['data']['user']['repositories']['totalCount']

def get_star_count():
  """fetches the total number of stars across all repositories the user owns"""
  query = '''
  query($login: String!) {
    user(login: $login) {
      repositories(ownerAffiliations: OWNER, first: 100) {
        nodes {
          stargazerCount
        }
      }
    }
  }
  '''
  variables = {'login': USER_NAME}
  response = run_query("get_star_count", query, variables)
  repos = response.json()['data']['user']['repositories']['nodes']
  return sum(repo['stargazerCount'] for repo in repos)

def get_pr_count():
  """fetches the total number of pull requests the user has created"""
  query = '''
  query($login: String!) {
    user(login: $login) {
      pullRequests {
        totalCount
      }
    }
  }
  '''
  variables = {'login': USER_NAME}
  response = run_query("get_pr_count", query, variables)
  return response.json()['data']['user']['pullRequests']['totalCount']

def get_issue_count():
  """fetches the total number of issues the user has created"""
  query = '''
  query($login: String!) {
    user(login: $login) {
      issues {
        totalCount
      }
    }
  }
  '''
  variables = {'login': USER_NAME}
  response = run_query("get_issue_count", query, variables)
  return response.json()['data']['user']['issues']['totalCount']

def get_contribution_count():
  """fetches the total contributions for the current year"""
  query = '''
  query($login: String!) {
    user(login: $login) {
      contributionsCollection {
        contributionCalendar {
          totalContributions
        }
      }
    }
  }
  '''
  variables = {'login': USER_NAME}
  response = run_query("get_contribution_count", query, variables)
  return response.json()['data']['user']['contributionsCollection']['contributionCalendar']['totalContributions']

def find_and_replace(root, element_id, new_text):
  """finds an element by its ID in SVG file and replaces its text with new_text"""
  element = root.find(f".//*[@id='{element_id}']")
  if element is not None:
    element.text = str(new_text)
    print(f"  Updated {element_id} to: {new_text}")
    return True
  else:
    print(f"  WARNING: Element with id '{element_id}' not found!")
    return False

def svg_format(root, element_id, new_text, length=0):
  """updates and formats text of elements. modifies the amount of dots in between key and value to align everything"""
  if isinstance(new_text, int):
    new_text = f"{new_text:,}"
  new_text = str(new_text)
  find_and_replace(root, element_id, new_text)
  just_len = max(0, length - len(new_text))
  if just_len <= 2:
    dot_map = {0: ' ', 1: ' ', 2: '. '}
    dot_string = dot_map.get(just_len, '')
  else:
    dot_string = ' ' + ('.' * just_len) + ' '
  find_and_replace(root, f"{element_id}_dots", dot_string)

def svg_overwriter(filename, stats):
  """parse svg files and updates their elements with latest stats"""
  print(f"\nUpdating {filename}...")

  parser = etree.XMLParser(remove_blank_text=False)
  tree = etree.parse(filename, parser)
  root = tree.getroot()

  for element_id, (value, length) in stats.items():
    svg_format(root, element_id, value, length)

  tree.write(filename, encoding='utf-8', xml_declaration=True)
  print(f"  Wrote changes to {filename}")

def commit_counter():
  """counts my total commits, using cache file"""
  total_commits = 0
  filename = 'cache/' + hashlib.sha256(USER_NAME.encode('utf-8')).hexdigest() + '.txt'
  with open(filename, 'r') as f:
    data = f.readlines()
  for line in data:
    total_commits += int(line.split()[2])
  return total_commits

def user_getter(username):
  """returns the account id of the username provided"""
  query = '''
  query($login: String!){
    user(login: $login){
      id
    }
  }
  '''
  variables = {'login': username}
  response = run_query("user_getter", query, variables)
  return response.json()['data']['user']['id']

if __name__ == "__main__":
  OWNER_ID = user_getter(USER_NAME)
  loc_data = loc_query(['OWNER', 'COLLABORATOR', 'ORGANIZATION_MEMBER'])  # also refreshes the cache commit_counter reads
  # fetched once, reused for both svgs; svg element id -> (value, dot-padding length)
  stats = {
    'commits': (commit_counter(), 5),
    'stars': (get_star_count(), 5),
    'prs': (get_pr_count(), 5),
    'issues': (get_issue_count(), 5),
    'contribs': (get_contribution_count(), 0),
    'repos_contrib': (get_contrib_count(), 0),
  }

  svg_overwriter('svg/light_stats.svg', stats)
  svg_overwriter('svg/dark_stats.svg', stats)
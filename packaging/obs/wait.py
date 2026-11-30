#!/usr/bin/env python3
"""Wait for the OBS workers that build one committed source revision."""

import hashlib
import sys
import time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import urlopen


def obs_xml(*path, **parameters):
    url = 'https://api.opensuse.org/public/' + '/'.join(quote(part, safe=':') for part in path)
    if parameters:
        url += '?' + urlencode(parameters)
    with urlopen(url, timeout=30) as response:
        return ET.parse(response).getroot()


def worker_result(target, project, package, digest):
    repository, arch = target
    history = obs_xml('build', project, repository, arch, '_jobhistory', package=package, limit='1')
    # The status page can still show the last push while the scheduler picks up
    # this one. Only the worker record carrying our own source hash is relevant.
    for job in history.findall('jobhist'):
        if job.get('srcmd5') == digest:
            return job.get('code')
    return None


def wait_for_builds(project, package, source, dsc):
    directory = ET.parse(source).getroot()
    entry = directory.find(f"entry[@name='{dsc.name}']")
    # OBS uses MD5 as its file identifier. The archives also carry independent
    # SHA-256 checksums in the Debian and pacman source recipes.
    if entry is None or entry.get('md5') != hashlib.md5(dsc.read_bytes()).hexdigest():
        sys.exit('The committed OBS source does not match this push.')
    digest = directory.attrib['srcmd5']
    print(f"Watching OBS source revision {directory.attrib['rev']} ({digest})", flush=True)
    pending = None
    previous_errors = {}
    while True:
        try:
            if pending is None:
                # Take the target list from project metadata. A not-yet-scheduled
                # architecture can be absent from _result just after a commit.
                meta = obs_xml('source', project, '_meta')
                pending = {(repo.attrib['name'], arch.text) for repo in meta.findall('repository')
                           for arch in repo.findall('arch')}
                if not pending:
                    sys.exit('The OBS project has no configured build targets.')
            results = obs_xml('build', project, '_result', package=package)
            errors = {}
            candidates = []
            for result in results.findall('result'):
                target = (result.attrib['repository'], result.attrib['arch'])
                status = result.find('status')
                if target not in pending or status is None:
                    continue
                code = status.attrib['code']
                if code in {'succeeded', 'finished', 'failed', 'unchanged'}:
                    candidates.append(target)
                elif code in {'disabled', 'excluded'}:
                    errors[target] = (code, status.findtext('details', ''))
                elif code in {'broken', 'unresolvable'}:
                    # These failures need no worker. Confirm the scheduler has
                    # evaluated our revision before reporting dependency errors.
                    try:
                        info = obs_xml('build', project, *target, package, '_buildinfo')
                    except HTTPError as exc:
                        if exc.code not in {400, 404}:
                            raise
                        # Invalid or missing recipes may have no buildinfo at all.
                        info = None
                    if info is None or info.findtext('srcmd5') == digest or info.findtext('rev') == directory.attrib['rev']:
                        errors[target] = (code, status.findtext('details', ''))
            for target, error in errors.items():
                if previous_errors.get(target) == error:
                    sys.exit(f"{target[0]}/{target[1]}: {' '.join(error)}")
            previous_errors = errors
            # 'finished' is a worker result awaiting a repository-wide scheduler
            # update. Another package or an unrelated dirty flag must not hold
            # every subsequent main push once our own workers have succeeded.
            with ThreadPoolExecutor(max_workers=4) as pool:
                jobs = {target: pool.submit(worker_result, target, project, package, digest)
                        for target in candidates}
                for target, job in jobs.items():
                    code = job.result()
                    if code in {'succeeded', 'unchanged'}:
                        pending.remove(target)
                        print(f'{target[0]}/{target[1]}: {code}', flush=True)
                    elif code == 'failed':
                        sys.exit(f'{target[0]}/{target[1]}: worker build failed')
            if not pending:
                return
            print(f'Waiting for {len(pending)} OBS target(s)', flush=True)
        except HTTPError as exc:
            if exc.code not in {404, 429, 500, 502, 503, 504}:
                raise
            print(f'OBS returned HTTP {exc.code}, checking again shortly.', flush=True)
        except (TimeoutError, URLError) as exc:
            print(f'OBS connection interrupted: {exc}', flush=True)
        time.sleep(30)


if __name__ == '__main__':
    project, package, source, dsc = sys.argv[1:]
    wait_for_builds(project, package, Path(source), Path(dsc))

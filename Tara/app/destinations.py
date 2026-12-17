"""Allowlisted site names and explicit HTTPS addresses. No shell or generated targets."""
from dataclasses import dataclass
from pathlib import PurePosixPath
import re
import subprocess
from urllib.parse import urlsplit
import desktop
import tiles

BROWSERS={"brave":"Brave","brava":"Brave","bravo":"Brave","chrome":"Chrome",
          "google chrome":"Chrome","edge":"Edge","microsoft edge":"Edge"}
BROWSER=r"(?:google chrome|microsoft edge|brave|brava|bravo|edge|chrome)"
LABEL=r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
HOST=re.compile(r"(?:"+LABEL+r"\.)+[a-z]{2,63}",re.ASCII)
URL_HINT=re.compile(r"(?:@|[a-z][a-z0-9+.-]*:|(?:^|\s)[a-z0-9-]+(?:\.|\s+dot\s+)[a-z0-9-]+)",re.I)

@dataclass(frozen=True)
class Destination:
    browser:str
    address:str

    def describe(self):
        return "Open in "+self.browser+" · "+self.address

def parse(request):
    m=re.fullmatch(r"(?:open|visit|load|navigate to|go to|take me to|launch) (.+)",request.strip(),re.I)
    if not m:return None
    arg=m[1]
    suffix=re.search(r" (?:in|with|on|using) (?:the )?("+BROWSER+r")(?: browser)?$",arg,re.I)
    prefix=re.match(r"("+BROWSER+r") (?:browser )?(?:and )?(?:then |in that )?(?:open |go to |visit |load )",arg,re.I)
    if suffix and prefix:return None
    browser="Chrome"
    if suffix:
        browser=BROWSERS[suffix[1].casefold()]
        arg=arg[:suffix.start()]
    elif prefix:
        browser=BROWSERS[prefix[1].casefold()]
        arg=arg[prefix.end():]
    if browser!="Chrome":
        for label,url in desktop.SITES.items():
            if arg.casefold()==label.casefold():return Destination(browser,url)
    if not URL_HINT.search(arg):return None
    arg=re.sub(r"^(?:the )?(?:website|site|url) ","",arg,flags=re.I)
    if re.match(r"^(?:the |my )?(?:file|folder)(?: |$)",arg,re.I):return None
    if not re.search(r"[:/]",arg) and PurePosixPath(arg).suffix.casefold() in desktop.EXTENSIONS:
        return None
    raw=re.sub(r"\s+dot\s+",".",arg,flags=re.I)
    if any(x.isspace() or ord(x)<32 or ord(x)>126 or x in '\\\x60"<>|@' for x in raw):
        raise ValueError("Give one HTTPS address without spaces or sign-in details.")
    parts=urlsplit(raw if "://" in raw else "https://"+raw)
    host=parts.netloc.lower()
    if (parts.scheme!="https" or not HOST.fullmatch(host) or len(host)>253
            or host.endswith((".internal",".local",".localhost",".lan"))
            or re.search(r"%(?:00|0a|0d|5c)",raw,re.I)):
        raise ValueError("Please use a plain HTTPS address with a domain name.")
    return Destination(browser,parts._replace(netloc=host,path=parts.path or "/").geturl())

def request_open(destination):
    if parse("open "+destination.address+" in "+destination.browser)!=destination:
        raise ValueError("Unable to verify that address.")
    path=tiles.browser_path(destination.browser)
    subprocess.Popen([str(path),destination.address],cwd=path.parent)
    return "Requested "+destination.address+" in "+destination.browser+". Page loading is unverified."

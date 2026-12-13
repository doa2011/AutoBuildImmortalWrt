# Only the user's project channel, never Github's unfiltered "latest".
# Stable project build integers are compared numerically after upstream semver.
def build_re:
  "^x86-64-v(?<major>0|[1-9][0-9]{0,2})\\.(?<minor>0|[1-9][0-9]{0,2})\\.(?<patch>0|[1-9][0-9]{0,2})-r(?<revision>[1-9][0-9]{0,5})$";
def buildkey:
  capture(build_re) | [.major,.minor,.patch,.revision] | map(tonumber);
def asset($tag; $name; $size_min; $size_max):
  select(type=="object" and .name==$name and .state=="uploaded")
  | select((.digest|type)=="string" and (.size|type)=="number")
  | select((.digest|test("^sha256:[0-9a-f]{64}$"))
           and (.size|floor)==.size and .size >= $size_min and .size <= $size_max)
  | select(.browser_download_url==
           ("https://github.com/doa2011/AutoBuildImmortalWrt/releases/download/"+$tag+"/"+$name))
  | {url:.browser_download_url, size, sha256:(.digest|ltrimstr("sha256:"))};
if type!="array" then error("invalid_release_list") else . end
| [
    .[] | select(type=="object")
    | select(.draft==false and .prerelease==false and (.published_at|type)=="string")
    | select((.tag_name|type)=="string" and (.tag_name|test(build_re)))
    | .tag_name as $tag
    | ($tag|buildkey) as $key
    | select($key > ($current|buildkey))
    | ($tag|capture(build_re)|[.major,.minor,.patch]|join(".")) as $version
    | ("immortalwrt-"+$version+"-x86-64-generic-squashfs-combined-efi.img.gz") as $name
    | select((.assets|type)=="array")
    | [.assets[]|asset($tag;$name;1048576;629145600)] as $images
    | [.assets[]|asset($tag;"upgrade-safe-x86-64.json";32;16384)] as $markers
    | select(($images|length)==1 and ($markers|length)==1)
    | { tag:$tag, key:$key, artifact:$name, image:$images[0], marker:$markers[0] }
  ]
| sort_by(.key) | last // null

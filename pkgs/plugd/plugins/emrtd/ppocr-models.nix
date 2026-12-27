/**
  PP-OCRv5 mobile text detection and recognition as ncnn models, converted
  with pnnx from the ONNX files RapidOCR publishes.

  `$out` holds `{det,rec,cls}.ncnn.{param,bin}` and `dict.txt`.
*/
{
  runCommand,
  fetchurl,
  pnnx,
}:
let
  base = "https://www.modelscope.cn/models/RapidAI/RapidOCR/resolve/v3.8.0";
  det = fetchurl {
    url = "${base}/onnx/PP-OCRv5/det/ch_PP-OCRv5_det_mobile.onnx";
    hash = "sha256-TZfESiDTCoGq0IfWo5awj3hsRjV0Kvw5H2Yh9caueK4=";
  };
  recognizer = fetchurl {
    url = "${base}/onnx/PP-OCRv5/rec/ch_PP-OCRv5_rec_mobile.onnx";
    hash = "sha256-WCX8fr+ErnpBK+BJggtNhtd2IPIEoEFpewSUZpsXQsU=";
  };
  # RapidOCR loads the angle classifier even when it does not call it.
  classifier = fetchurl {
    url = "${base}/onnx/PP-OCRv4/cls/ch_ppocr_mobile_v2.0_cls_mobile.onnx";
    hash = "sha256-5HrO32YyMPiGP/GrDmTdLYK4OPzrWVcUbasYWonWIVw=";
  };
  dict = fetchurl {
    url = "${base}/paddle/PP-OCRv5/rec/ch_PP-OCRv5_rec_mobile/ppocrv5_dict.txt";
    hash = "sha256-0Zeen3lMRkwNLgtwp/4U3ZeOncZEwOcfFBWM34NCrxs=";
  };
in
runCommand "ppocrv5-mobile-ncnn" { nativeBuildInputs = [ pnnx ]; } ''
  mkdir -p $out
  cp ${det} det.onnx
  cp ${recognizer} rec.onnx
  cp ${classifier} cls.onnx
  # Two input shapes make pnnx keep width and height dynamic. Quoted:
  # stdenv sets nullglob, which drops an unquoted [..] that matches no file.
  pnnx det.onnx 'inputshape=[1,3,320,320]' 'inputshape2=[1,3,256,256]'
  pnnx rec.onnx 'inputshape=[1,3,48,160]' 'inputshape2=[1,3,48,256]'
  pnnx cls.onnx 'inputshape=[1,3,48,192]'
  install -m644 -t $out {det,rec,cls}.ncnn.{param,bin}
  install -m644 ${dict} $out/dict.txt
''

package
{
   import net.wg.gui.lobby.components.BrowserView;
   
   [Embed(source="/_assets/assets.swf", symbol="symbol2")]
   public dynamic class BrowserViewUI extends BrowserView
   {
      
      public function BrowserViewUI()
      {
         super();
         this.__setProp_screenBg_BrowserViewUI_screenBg_0();
         this.__setProp_closeBtn_BrowserViewUI_closeBtn_0();
      }
      
      internal function __setProp_screenBg_BrowserViewUI_screenBg_0() : *
      {
         try
         {
            screenBg["componentInspectorSetting"] = true;
         }
         catch(e:Error)
         {
         }
         screenBg.UIID = 58458113;
         screenBg.enabled = true;
         screenBg.enableInitCallback = false;
         screenBg.isShowHeaderBg = false;
         screenBg.visible = true;
         try
         {
            screenBg["componentInspectorSetting"] = false;
         }
         catch(e:Error)
         {
         }
      }
      
      internal function __setProp_closeBtn_BrowserViewUI_closeBtn_0() : *
      {
         try
         {
            closeBtn["componentInspectorSetting"] = true;
         }
         catch(e:Error)
         {
         }
         closeBtn.namespace1::UIID = 58458112;
         closeBtn.namespace2::autoRepeat = false;
         closeBtn.namespace2::autoSize = "none";
         closeBtn.namespace2::data = "";
         closeBtn.namespace3::inspectableDisabledFillPadding = {
            "top":0,
            "right":0,
            "bottom":0,
            "left":0
         };
         closeBtn.namespace4::enabled = true;
         closeBtn.namespace5::enableInitCallback = false;
         closeBtn.namespace2::focusable = true;
         closeBtn.namespace3::helpDirection = "T";
         closeBtn.namespace3::helpText = "";
         closeBtn.namespace2::label = "";
         closeBtn.namespace3::paddingHorizontal = 5;
         closeBtn.namespace2::selected = false;
         closeBtn.namespace2::soundId = "";
         closeBtn.namespace2::soundType = "normal";
         closeBtn.namespace2::toggle = false;
         closeBtn.namespace3::tooltip = "";
         closeBtn.namespace6::visible = true;
         try
         {
            closeBtn["componentInspectorSetting"] = false;
         }
         catch(e:Error)
         {
         }
      }
   }
}

namespace namespace1 = "net.wg.infrastructure.interfaces.entity:IIdentifiable";
namespace namespace2 = "net.wg.gui.interfaces:ISoundButton";
namespace namespace3 = "net.wg.gui.interfaces:ISoundButtonEx";
namespace namespace4 = "net.wg.infrastructure.interfaces:IMovieClip";
namespace namespace5 = "net.wg.infrastructure.interfaces:IUIComponentEx";
namespace namespace6 = "net.wg.infrastructure.interfaces.entity:IDisplayable";
